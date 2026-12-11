"""Testes de imprevisibilidade e correções de busca. Não usam o holdout."""

from __future__ import annotations

import math

import numpy as np
from scipy.stats import chi2, norm


def acf(x: np.ndarray, lag: int) -> float:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) <= lag + 2:
        return 0.0
    x = x - x.mean()
    den = float(np.dot(x, x))
    if den <= 0:
        return 0.0
    return float(np.dot(x[:-lag], x[lag:]) / den)


def ljung_box(x: np.ndarray, lags: int = 10) -> dict:
    """Ljung e Box, Biometrika, 1978. Q ~ qui-quadrado com `lags` graus."""
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    lags = int(min(lags, n // 5 if n > 20 else 1))
    if n < 20 or lags < 1:
        return {"stat": None, "pvalue": None, "lags": lags, "n": n}
    q = 0.0
    for k in range(1, lags + 1):
        rho = acf(x, k)
        q += rho * rho / (n - k)
    stat = n * (n + 2) * q
    pvalue = float(chi2.sf(stat, lags))
    return {"stat": float(stat), "pvalue": pvalue, "lags": lags, "n": n, "reject_5pct": pvalue < 0.05}


def runs_test(signs: np.ndarray) -> dict:
    """Teste de corridas para uma sequência binária. H0: ordem aleatória."""
    s = np.asarray(signs)
    s = s[np.isfinite(s.astype(float))]
    s = (s > 0).astype(int)
    n = len(s)
    if n < 20:
        return {"stat": None, "pvalue": None, "n": n}
    n1 = int(s.sum())
    n0 = n - n1
    if n0 == 0 or n1 == 0:
        return {"stat": None, "pvalue": None, "n": n, "runs": 1}
    runs = 1 + int(np.sum(s[1:] != s[:-1]))
    mean = 2 * n0 * n1 / n + 1
    var = (2 * n0 * n1 * (2 * n0 * n1 - n)) / (n * n * (n - 1))
    if var <= 0:
        return {"stat": 0.0, "pvalue": 1.0, "n": n, "runs": runs}
    z = (runs - mean) / math.sqrt(var)
    pvalue = float(2 * norm.sf(abs(z)))
    return {"stat": float(z), "pvalue": pvalue, "n": n, "runs": runs, "reject_5pct": pvalue < 0.05}


def variance_ratio(returns: np.ndarray, q: int = 4) -> dict:
    """Lo e MacKinlay, Review of Financial Studies, 1988. M1 sob homocedasticidade."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    t = len(r)
    if t < q * 10 or q < 2:
        return {"vr": None, "stat": None, "pvalue": None, "q": q, "n": t}
    mu = r.mean()
    demean = r - mu
    var1 = float(np.dot(demean, demean) / t)
    if var1 <= 0:
        return {"vr": None, "stat": None, "pvalue": None, "q": q, "n": t}
    acc = np.cumsum(demean)
    comp = acc[q - 1 :] - np.concatenate([[0.0], acc[: -(q)]])
    # overlapping q-period sums; length t-q+1
    nq = len(comp)
    varq = float(np.dot(comp, comp) / nq)
    vr = (varq / q) / var1
    phi = 2 * (2 * q - 1) * (q - 1) / (3 * q * t)
    stat = (vr - 1.0) / math.sqrt(phi) if phi > 0 else 0.0
    pvalue = float(2 * norm.sf(abs(stat)))
    return {"vr": float(vr), "stat": float(stat), "pvalue": pvalue, "q": q, "n": t, "reject_5pct": pvalue < 0.05}


def permutation_entropy(x: np.ndarray, order: int = 4) -> dict:
    """Bandt e Pompe, Physical Review Letters, 2002. Normalizada por log2(order!)."""
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n <= order + 2:
        return {"entropy": None, "normalized": None, "n": n, "order": order}
    patterns: dict[tuple, int] = {}
    for i in range(n - order + 1):
        window = x[i : i + order]
        key = tuple(np.argsort(window, kind="mergesort").tolist())
        patterns[key] = patterns.get(key, 0) + 1
    total = sum(patterns.values())
    h = 0.0
    for count in patterns.values():
        p = count / total
        h -= p * math.log2(p)
    max_h = math.log2(math.factorial(order))
    return {
        "entropy": float(h),
        "normalized": float(h / max_h) if max_h else None,
        "n_patterns": len(patterns),
        "n": n,
        "order": order,
    }


def binary_entropy(p: float) -> float:
    p = min(1.0, max(0.0, float(p)))
    if p <= 0.0 or p >= 1.0:
        return 0.0
    return float(-p * math.log2(p) - (1 - p) * math.log2(1 - p))


def fano_accuracy_ceiling(conditional_entropy_bits: float) -> float:
    """Para um rótulo binário, H(Y|X) <= h(Pe). O teto de acerto é 1 - Pe_min."""
    h = min(1.0, max(0.0, float(conditional_entropy_bits)))
    lo, hi = 0.0, 0.5
    for _ in range(60):
        mid = (lo + hi) / 2
        if binary_entropy(mid) < h:
            lo = mid
        else:
            hi = mid
    return float(1.0 - hi)


def plugin_mutual_info(x_discrete: np.ndarray, y_binary: np.ndarray) -> dict:
    mask = np.isfinite(x_discrete.astype(float)) & np.isfinite(y_binary.astype(float))
    x = np.asarray(x_discrete)[mask].astype(int)
    y = (np.asarray(y_binary)[mask] > 0.5).astype(int)
    n = len(y)
    if n < 50:
        return {"mi_bits": None, "h_y": None, "h_cond": None, "accuracy_ceiling": None, "n": n}
    hy = binary_entropy(float(y.mean()))
    joint: dict[tuple, int] = {}
    mx: dict[int, int] = {}
    for a, b in zip(x.tolist(), y.tolist()):
        joint[(a, b)] = joint.get((a, b), 0) + 1
        mx[a] = mx.get(a, 0) + 1
    hx = 0.0
    for count in mx.values():
        p = count / n
        hx -= p * math.log2(p)
    hxy = 0.0
    for count in joint.values():
        p = count / n
        hxy -= p * math.log2(p)
    mi = max(0.0, hx + hy - hxy)
    hcond = max(0.0, hy - mi)
    return {
        "mi_bits": float(mi),
        "h_y": float(hy),
        "h_cond": float(hcond),
        "accuracy_ceiling": fano_accuracy_ceiling(hcond),
        "n": n,
    }


def holm_reject(pvalues: list[float], alpha: float = 0.05) -> list[bool]:
    """Holm, 1979. Rejeita enquanto p_(i) <= alpha / (m - i + 1)."""
    m = len(pvalues)
    order = np.argsort(pvalues)
    reject = [False] * m
    for rank, idx in enumerate(order):
        threshold = alpha / (m - rank)
        if pvalues[idx] <= threshold:
            reject[idx] = True
        else:
            break
    return reject


def pbo_cscv(block_scores: np.ndarray) -> dict:
    """CSCV de Bailey, Borwein, López de Prado e Zhu, Journal of Computational Finance, 2017.

    block_scores: (S, N), S par. PBO é a fração das combinações em que o melhor
    no treino fica abaixo da mediana fora da amostra.
    """
    from itertools import combinations

    scores = np.asarray(block_scores, dtype=float)
    s_blocks, n_models = scores.shape
    if s_blocks < 4 or s_blocks % 2 or n_models < 2:
        return {"pbo": None, "combinations": 0, "n_models": int(n_models)}
    half = s_blocks // 2
    worse = 0
    total = 0
    for comb in combinations(range(s_blocks), half):
        is_idx = list(comb)
        oos_idx = [i for i in range(s_blocks) if i not in is_idx]
        is_mean = np.nanmean(scores[is_idx], axis=0)
        if not np.isfinite(is_mean).any():
            continue
        best = int(np.nanargmax(is_mean))
        oos_mean = np.nanmean(scores[oos_idx], axis=0)
        finite = np.isfinite(oos_mean)
        if not finite[best]:
            continue
        # posto 1 = melhor. Abaixo da mediana => posto > N/2.
        rank = 1 + int(np.sum(oos_mean[finite] > oos_mean[best]))
        n_finite = int(finite.sum())
        if rank > n_finite / 2:
            worse += 1
        total += 1
    return {
        "pbo": None if total == 0 else worse / total,
        "combinations": total,
        "n_models": int(n_models),
        "definition": "fração em que o melhor IS tem posto OOS abaixo da mediana",
    }
