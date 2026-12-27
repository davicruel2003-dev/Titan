"""HMM gaussiano de 2 estados. Só o filtro forward entra na decisão.

Auditoria Ciclo 2:
- `fit_hmm` usa Baum-Welch e DEVE ser chamado exclusivamente sobre dados de treino
  de cada fold (nunca sobre validação/teste).
- `forward_filter` e `forward_regime_matrix` usam exclusivamente filtragem forward
  causal P(state_t | x_{1:t}), sem suavização retroativa e sem vazamento futuro.
"""

from __future__ import annotations

import math

import numpy as np

REGIME_NAMES = (
    "hmm_high_vol_prob",
    "hmm_vol_regime_change",
    "regime_trend_efficiency",
    "regime_state_code",
)


def _norm_pdf(x: float, mean: float, var: float) -> float:
    var = max(var, 1e-8)
    return math.exp(-0.5 * (x - mean) ** 2 / var) / math.sqrt(2.0 * math.pi * var)


def fit_hmm(returns: np.ndarray, n_iter: int = 12, seed: int = 0) -> dict:
    """Ajusta HMM gaussiano de 2 estados (baixa vs alta volatilidade) nos retornos de treino."""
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


def forward_filter(returns: np.ndarray, params: dict, *, reset_on_nan: bool = False) -> np.ndarray:
    """Probabilidade filtrada do estado de alta volatilidade P(high_vol_t | x_{1:t}). Estritamente causal."""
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
            if reset_on_nan:
                alpha = None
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


def classify_regime_label(high_vol_prob: float, trend_efficiency: float) -> str:
    """Classifica o regime em 4 estados explícitos de tendência × volatilidade."""
    if not (math.isfinite(high_vol_prob) and math.isfinite(trend_efficiency)):
        return "UNKNOWN"
    is_trend = trend_efficiency >= 0.30
    is_high_vol = high_vol_prob >= 0.60
    if is_trend and not is_high_vol:
        return "TREND_LOW_VOL"
    if is_trend and is_high_vol:
        return "TREND_HIGH_VOL"
    if not is_trend and not is_high_vol:
        return "SIDEWAYS_LOW_VOL"
    return "SIDEWAYS_HIGH_VOL"


def _regime_code(high_vol_prob: float, trend_efficiency: float) -> float:
    if not (math.isfinite(high_vol_prob) and math.isfinite(trend_efficiency)):
        return float("nan")
    is_trend = trend_efficiency >= 0.30
    is_high_vol = high_vol_prob >= 0.60
    if not is_trend and not is_high_vol:
        return 0.0  # SIDEWAYS_LOW_VOL
    if not is_trend and is_high_vol:
        return 1.0  # SIDEWAYS_HIGH_VOL
    if is_trend and not is_high_vol:
        return 2.0  # TREND_LOW_VOL
    return 3.0  # TREND_HIGH_VOL


def forward_regime_matrix(
    open_time_ms: np.ndarray,
    close: np.ndarray,
    params: dict,
    *,
    bar_ms: int = 60_000,
    eff_window: int = 12,
) -> np.ndarray:
    """Inferência forward causal de regime de mercado respeitando lacunas temporais.

    Os parâmetros `params` devem vir de `fit_hmm` executado exclusivamente no treino.
    """
    times = np.asarray(open_time_ms, dtype=np.int64)
    c = np.asarray(close, dtype=float)
    n = len(c)
    out = np.full((n, len(REGIME_NAMES)), np.nan, dtype=float)
    if n < 2:
        return out

    valid = np.isfinite(c) & (c > 0.0)
    delta = np.diff(times)
    if np.any(delta <= 0):
        return out

    boundaries = {0, n}
    boundaries.update((np.flatnonzero(delta != int(bar_ms)) + 1).tolist())
    boundaries.update((np.flatnonzero(~valid)).tolist())
    boundaries.update((np.flatnonzero(~valid) + 1).tolist())
    ordered = sorted(boundaries)

    for start, end in zip(ordered[:-1], ordered[1:]):
        seg_len = end - start
        if seg_len < 2 or not np.all(valid[start:end]):
            continue
        seg_c = c[start:end]
        log_ret = np.full(seg_len, np.nan, dtype=float)
        log_ret[1:] = np.diff(np.log(seg_c))
        hv = forward_filter(log_ret, params, reset_on_nan=True)
        hv_chg = np.full(seg_len, np.nan, dtype=float)
        if seg_len > 2:
            hv_chg[2:] = hv[2:] - hv[1:-1]

        eff = np.full(seg_len, np.nan, dtype=float)
        if seg_len > eff_window:
            abs_diff = np.abs(np.diff(seg_c))
            csum = np.cumsum(np.insert(abs_diff, 0, 0.0))
            path = csum[eff_window:] - csum[:-eff_window]
            net = np.abs(seg_c[eff_window:] - seg_c[:-eff_window])
            eff[eff_window:] = np.clip(net / np.maximum(path, 1e-12), 0.0, 1.0)

        code = np.array(
            [_regime_code(float(hv[i]), float(eff[i])) for i in range(seg_len)],
            dtype=float,
        )
        out[start:end, 0] = hv
        out[start:end, 1] = hv_chg
        out[start:end, 2] = eff
        out[start:end, 3] = code

    return out
