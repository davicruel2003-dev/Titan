"""Análise causal de sessões e horários OTC (Ciclo 2 — TITAN VISION AI).

Todos os parâmetros de qualidade por horário são ajustados estritamente dentro
do conjunto de treinamento de cada fold. Nenhum horário é presumido vantajoso
sem evidência estatística.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np

from .auto_paper import ASSUMED_PAYOUT_RATE
from .stats import wilson_interval

BRT = timezone(timedelta(hours=-3))
SESSION_NAMES = (
    "session_hour_edge",
    "session_hour_quality",
    "session_block_id",
    "session_is_transition",
)
TRANSITION_UTC_HOURS = frozenset({0, 7, 8, 12, 13, 16, 17, 21, 22})


def utc_hour_from_ms(open_time_ms: np.ndarray) -> np.ndarray:
    times = np.asarray(open_time_ms, dtype=np.int64)
    return ((times // 3_600_000) % 24).astype(int)


def brt_hour_from_ms(open_time_ms: np.ndarray) -> np.ndarray:
    return (utc_hour_from_ms(open_time_ms) - 3) % 24


def session_block_id_from_utc_hour(utc_hour: int) -> int:
    """Classifica bloco de sessão OTC: 0=ASIA, 1=EUROPE, 2=NY, 3=OFF_HOURS."""
    h = int(utc_hour) % 24
    if 0 <= h < 7:
        return 0
    if 7 <= h < 13:
        return 1
    if 13 <= h < 21:
        return 2
    return 3


def session_block_name(block_id: int) -> str:
    return ("ASIA_OTC", "EUROPE_OTC", "NY_OTC", "OFF_HOURS_OTC")[int(block_id) % 4]


def fit_session_profile(
    open_time_ms: np.ndarray,
    y_dir: np.ndarray,
    pred_probs: np.ndarray | None = None,
    *,
    min_samples: int = 30,
    payout_rate: float = ASSUMED_PAYOUT_RATE,
    shrinkage_n: float = 100.0,
) -> dict[str, Any]:
    """Ajusta perfil empírico por hora UTC exclusivamente nos dados de treino.

    Se `pred_probs` for fornecido, mede a acurácia direcional real das previsões
    (p >= 0.5 -> COMPRA, p < 0.5 -> VENDA) em cada horário; caso contrário, mede
    o desvio empírico da taxa base de alta em relação a 0.5.
    """
    times = np.asarray(open_time_ms, dtype=np.int64)
    y = np.asarray(y_dir, dtype=float)
    hours = utc_hour_from_ms(times)
    breakeven = 1.0 / (1.0 + float(payout_rate))

    if pred_probs is not None:
        probs = np.asarray(pred_probs, dtype=float)
        valid = np.isfinite(y) & np.isfinite(probs) & ((y == 0.0) | (y == 1.0))
        hits = ((probs >= 0.5) & (y == 1.0)) | ((probs < 0.5) & (y == 0.0))
    else:
        valid = np.isfinite(y) & ((y == 0.0) | (y == 1.0))
        hits = (y == 1.0)

    by_utc_hour: dict[int, dict[str, Any]] = {}
    low_quality_hours: list[int] = []

    for h in range(24):
        mask = valid & (hours == h)
        n = int(np.sum(mask))
        wins = int(np.sum(hits[mask])) if n > 0 else 0
        if n > 0:
            wr = wins / float(n)
            ci_lo, ci_hi = wilson_interval(wins, n)
            ev = wr * float(payout_rate) - (1.0 - wr)
            # Encolhimento bayesiano para evitar sobreajuste em amostras pequenas
            shrunk_edge = (wr - 0.5) * (n / (n + float(shrinkage_n)))
        else:
            wr = 0.5
            ci_lo, ci_hi = 0.0, 1.0
            ev = -1.0
            shrunk_edge = 0.0

        # Só marca horário como baixa qualidade quando há amostra suficiente E evidência negativa
        is_low_quality = bool(n >= min_samples and ci_hi < breakeven and wr < 0.495)
        if is_low_quality:
            low_quality_hours.append(h)

        by_utc_hour[h] = {
            "utc_hour": h,
            "brt_hour": (h - 3) % 24,
            "session_block": session_block_name(session_block_id_from_utc_hour(h)),
            "n": n,
            "wins": wins,
            "win_rate": round(wr, 4),
            "wilson95": [round(ci_lo, 4), round(ci_hi, 4)],
            "hypothetical_ev": round(ev, 4),
            "shrunk_edge": round(shrunk_edge, 6),
            "low_quality": is_low_quality,
            "statistically_advantaged": bool(n >= min_samples and ci_lo > breakeven),
        }

    return {
        "by_utc_hour": by_utc_hour,
        "low_quality_utc_hours": low_quality_hours,
        "breakeven_wr": round(breakeven, 4),
        "min_samples": int(min_samples),
        "governance_note": "Perfil ajustado exclusivamente no treino; nenhum horário é presumido vantajoso sem prova estatística.",
    }


def transform_session_features(
    open_time_ms: np.ndarray,
    profile: dict[str, Any],
) -> np.ndarray:
    """Transforma timestamps em features causais usando perfil ajustado no treino."""
    hours = utc_hour_from_ms(open_time_ms)
    n = len(hours)
    out = np.zeros((n, len(SESSION_NAMES)), dtype=float)
    by_hour = profile.get("by_utc_hour", {}) if isinstance(profile, dict) else {}

    for i, h in enumerate(hours):
        h_int = int(h)
        info = by_hour.get(h_int) or by_hour.get(str(h_int)) or {}
        out[i, 0] = float(info.get("shrunk_edge", 0.0))
        out[i, 1] = 0.0 if bool(info.get("low_quality", False)) else 1.0
        out[i, 2] = float(session_block_id_from_utc_hour(h_int))
        out[i, 3] = 1.0 if h_int in TRANSITION_UTC_HOURS else 0.0
    return out
