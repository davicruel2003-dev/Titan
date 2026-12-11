"""Campeão e desafiante. Uma perda não dispara treino."""

from __future__ import annotations

from .protocol import PROTOCOL
from .stats import binomial_vs_half, two_proportion_z


def should_open_cycle(*, now_ms: int, last_cycle_ms: int | None, new_resolved: int) -> tuple[bool, str]:
    if new_resolved < int(PROTOCOL["retrain_min_new_resolved"]):
        return False, "amostra nova insuficiente — uma perda não retreina o modelo"
    if last_cycle_ms is not None and now_ms - last_cycle_ms < int(PROTOCOL["retrain_min_interval_ms"]):
        return False, "intervalo mínimo de 24h ainda não passou"
    return True, "ciclo periódico autorizado"


def compare_promotion(champion: dict, challenger: dict) -> dict:
    """Promove só com vantagem significativa no holdout posterior."""
    nc = int(challenger.get("n") or 0)
    hc = int(challenger.get("hits") or 0)
    np_ = int(champion.get("n") or 0)
    hp = int(champion.get("hits") or 0)
    min_n = int(PROTOCOL["promotion_min_signals"])
    alpha = float(PROTOCOL["promotion_alpha"])
    if nc < min_n:
        return {"promote": False, "reason": "desafiante com amostra insuficiente", "p_value": None}
    if np_ >= min_n:
        test = two_proportion_z(hc, nc, hp, np_)
        promote = test["p_value"] is not None and test["p_value"] < alpha and (hc / nc) > (hp / np_)
        return {"promote": promote, "reason": "teste de duas proporções no holdout novo", **test}
    half = binomial_vs_half(hc, nc)
    promote = half["p_value"] is not None and half["p_value"] < alpha and (hc / nc) > 0.5
    return {
        "promote": promote,
        "reason": "campeão sem sinais; desafiante comparado com 0,5 no holdout novo",
        **half,
    }


def should_suspend_asset(recent_hits: int, recent_n: int) -> dict:
    """Sequência curta não suspende. Só uma janela com amostra mínima."""
    minimum = int(PROTOCOL["suspend_min_sample"])
    if recent_n < minimum:
        return {"suspend": False, "reason": "sequência curta não remove o ativo"}
    from .stats import wilson_interval

    interval = wilson_interval(recent_hits, recent_n)
    if interval is None or interval[0] > 0.50:
        return {"suspend": False, "reason": "janela ainda não mostra deterioração", "wilson": interval}
    return {"suspend": True, "reason": "janela longa com limite inferior do IC em ou abaixo de 50%", "wilson": interval, "reversible": True}
