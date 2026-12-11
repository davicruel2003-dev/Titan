"""HMM gaussiano de 2 estados. Só o filtro forward entra na decisão."""

from __future__ import annotations

import math

import numpy as np


def _norm_pdf(x: float, mean: float, var: float) -> float:
    var = max(var, 1e-8)
    return math.exp(-0.5 * (x - mean) ** 2 / var) / math.sqrt(2.0 * math.pi * var)


def fit_hmm(returns: np.ndarray, n_iter: int = 12, seed: int = 0) -> dict:
    x = np.asarray(returns, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) < 30:
        mu = float(np.mean(x)) if len(x) else 0.0
        var = float(np.var(x) + 1e-4) if len(x) else 1e-4
        return {
            "mu": [mu, mu],
            "var": [var * 0.5, var * 1.5],
            "trans": [[0.95, 0.05], [0.10, 0.90]],
            "pi": [0.7, 0.3],
            "fitted": False,
        }
    rng = np.random.default_rng(seed)
    std = float(np.std(x) + 1e-6)
    mu = np.array([float(np.mean(x)), float(np.mean(x))])
    var = np.array([std * std * 0.4, std * std * 1.8])
    trans = np.array([[0.95, 0.05], [0.08, 0.92]])
    pi = np.array([0.6, 0.4])
    n = len(x)
    for _ in range(n_iter):
        gamma = np.zeros((n, 2))
        xi = np.zeros((2, 2))
        scale = np.zeros(n)
        alpha = pi * np.array([_norm_pdf(x[0], mu[k], var[k]) for k in range(2)])
        scale[0] = alpha.sum() + 1e-300
        alpha /= scale[0]
        alphas = [alpha]
        for t in range(1, n):
            emit = np.array([_norm_pdf(x[t], mu[k], var[k]) for k in range(2)])
            alpha = emit * (alpha @ trans)
            scale[t] = alpha.sum() + 1e-300
            alpha = alpha / scale[t]
            alphas.append(alpha)
        beta = np.ones(2)
        gamma[-1] = alphas[-1]
        for t in range(n - 2, -1, -1):
            emit_next = np.array([_norm_pdf(x[t + 1], mu[k], var[k]) for k in range(2)])
            beta = trans @ (emit_next * beta)
            beta = beta / (beta.sum() + 1e-300)
            gamma[t] = alphas[t] * beta
            gamma[t] /= gamma[t].sum() + 1e-300
            xi += np.outer(alphas[t], emit_next * beta) * trans
        xi = xi / (xi.sum() + 1e-300)
        pi = gamma[0]
        trans = xi / np.maximum(xi.sum(axis=1, keepdims=True), 1e-300)
        for k in range(2):
            w = gamma[:, k]
            ws = w.sum() + 1e-300
            mu[k] = float(np.dot(w, x) / ws)
            var[k] = float(np.dot(w, (x - mu[k]) ** 2) / ws + 1e-8)
    order = np.argsort(var)
    return {
        "mu": mu[order].tolist(),
        "var": var[order].tolist(),
        "trans": trans[order][:, order].tolist(),
        "pi": pi[order].tolist(),
        "fitted": True,
    }


def forward_filter(returns: np.ndarray, params: dict) -> np.ndarray:
    """Probabilidade filtrada do estado de alta volatilidade. Causal."""
    x = np.asarray(returns, dtype=float)
    mu = np.array(params["mu"], dtype=float)
    var = np.array(params["var"], dtype=float)
    trans = np.array(params["trans"], dtype=float)
    pi = np.array(params["pi"], dtype=float)
    high = int(np.argmax(var))
    out = np.full(len(x), np.nan)
    alpha = None
    for t, value in enumerate(x):
        if not math.isfinite(value):
            continue
        emit = np.array([_norm_pdf(float(value), mu[k], var[k]) for k in range(2)])
        if alpha is None:
            alpha = pi * emit
        else:
            alpha = emit * (alpha @ trans)
        total = alpha.sum()
        if total <= 0:
            alpha = np.array([0.5, 0.5])
        else:
            alpha = alpha / total
        out[t] = float(alpha[high])
    return out
