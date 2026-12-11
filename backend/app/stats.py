"""Intervalos de Wilson, teste de duas proporções e Deflated Sharpe Ratio.

DSR: Bailey & López de Prado, Journal of Portfolio Management, 2014.
O Sharpe aqui é unitário (acerto +1 / erro -1), não monetário.
"""

from __future__ import annotations

import math

from statistics import NormalDist

_ND = NormalDist()
EULER = 0.5772156649015328606
Z95 = 1.959963984540054


def wilson_interval(successes: int, n: int, z: float = Z95) -> tuple[float, float] | None:
    if n <= 0:
        return None
    successes = max(0, min(int(successes), int(n)))
    n = int(n)
    p = successes / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    margin = z * math.sqrt((p * (1.0 - p) / n) + z2 / (4.0 * n * n)) / denom
    return (max(0.0, center - margin), min(1.0, center + margin))


def two_proportion_z(h1: int, n1: int, h2: int, n2: int) -> dict:
    """Teste unilateral H1: p1 > p2. Devolve z e p-valor."""
    if n1 <= 0 or n2 <= 0:
        return {"z": None, "p_value": None, "p1": None, "p2": None}
    p1 = h1 / n1
    p2 = h2 / n2
    p = (h1 + h2) / (n1 + n2)
    se2 = p * (1.0 - p) * (1.0 / n1 + 1.0 / n2)
    if se2 <= 0:
        if p1 > p2:
            return {"z": math.inf, "p_value": 0.0, "p1": p1, "p2": p2}
        return {"z": 0.0, "p_value": 1.0, "p1": p1, "p2": p2}
    z = (p1 - p2) / math.sqrt(se2)
    p_value = 1.0 - _ND.cdf(z)
    return {"z": z, "p_value": p_value, "p1": p1, "p2": p2}


def binomial_vs_half(successes: int, n: int) -> dict:
    """Unilateral H1: p > 0.5, aproximação normal com correção."""
    if n <= 0:
        return {"z": None, "p_value": None}
    p = successes / n
    se = math.sqrt(0.25 / n)
    z = (p - 0.5) / se
    return {"z": z, "p_value": 1.0 - _ND.cdf(z), "p": p}


def _moments(values: list[float]) -> tuple[float, float, float, float]:
    n = len(values)
    if n < 3:
        return (0.0, 0.0, 0.0, 3.0)
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    std = math.sqrt(var) if var > 0 else 0.0
    if std == 0:
        return (mean, 0.0, 0.0, 3.0)
    skew = sum(((v - mean) / std) ** 3 for v in values) / n
    kurt = sum(((v - mean) / std) ** 4 for v in values) / n
    return (mean, std, skew, kurt)


def sharpe_unit(returns: list[float]) -> dict:
    mean, std, skew, kurt = _moments(returns)
    sr = mean / std if std > 0 else 0.0
    return {"sharpe": sr, "mean": mean, "std": std, "skew": skew, "kurtosis_raw": kurt, "n": len(returns)}


def probabilistic_sharpe(sr: float, sr_benchmark: float, n: int, skew: float, kurt_raw: float) -> float:
    """PSR(SR*) de Bailey & López de Prado. kurt_raw normal = 3."""
    if n < 3:
        return 0.0
    denom_inner = 1.0 - skew * sr + ((kurt_raw - 1.0) / 4.0) * sr * sr
    if denom_inner <= 1e-12:
        denom_inner = 1e-12
    z = ((sr - sr_benchmark) * math.sqrt(n - 1)) / math.sqrt(denom_inner)
    return float(_ND.cdf(z))


def expected_max_sharpe(trial_sharpes: list[float]) -> float:
    """SR0 ≈ sqrt(V) * [(1-γ) z(1-1/N) + γ z(1-1/(N e))]. N<2 devolve 0."""
    n = len(trial_sharpes)
    if n < 2:
        return 0.0
    mean = sum(trial_sharpes) / n
    var = sum((s - mean) ** 2 for s in trial_sharpes) / (n - 1)
    if var <= 0:
        return 0.0
    z1 = _ND.inv_cdf(1.0 - 1.0 / n)
    z2 = _ND.inv_cdf(1.0 - 1.0 / (n * math.e))
    return math.sqrt(var) * ((1.0 - EULER) * z1 + EULER * z2)


def deflated_sharpe(returns: list[float], trial_sharpes: list[float]) -> dict:
    stats = sharpe_unit(returns)
    sr0 = expected_max_sharpe(trial_sharpes)
    dsr = probabilistic_sharpe(stats["sharpe"], sr0, stats["n"], stats["skew"], stats["kurtosis_raw"])
    return {
        "kind": "DSR_UNITARIO_NAO_MONETARIO",
        "note": "Sharpe de acertos +1/-1. Não é retorno em dinheiro. Payout não autenticado.",
        "sharpe": stats["sharpe"],
        "sr0": sr0,
        "dsr": dsr,
        "n_returns": stats["n"],
        "n_trials": len(trial_sharpes),
        "skew": stats["skew"],
        "kurtosis_raw": stats["kurtosis_raw"],
    }
