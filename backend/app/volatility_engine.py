"""Motor causal de previsão de volatilidade — NÃO direcional (Ciclo 45).

Prevê 6 estados/eventos de volatilidade estritamente separados de direção:
1. expansion            — expansão de volatilidade futura
2. contraction          — contração de volatilidade futura
3. sideways_compression — período lateral / baixa eficiência direcional
4. reversal_risk        — risco elevado de reversão / whipsaw
5. instability          — instabilidade / vol-of-vol elevada
6. extreme_move         — movimento extremo (|retorno| > 2 * ATR atual)

Garantia estrita de causalidade: features em t usam exclusivamente barras <= t.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

PREDICTION_KIND = "VOLATILITY_NON_DIRECTIONAL"

VOLATILITY_FEATURE_NAMES: tuple[str, ...] = (
    "rv_5",
    "rv_15",
    "rv_30",
    "rv_ratio_5_30",
    "parkinson_15",
    "vol_of_vol_15",
    "atr_pct_rank_60",
    "range_zscore_20",
    "whipsaw_10",
    "abs_ret_max_10",
)

VOLATILITY_TARGET_NAMES: tuple[str, ...] = (
    "expansion",
    "contraction",
    "sideways_compression",
    "reversal_risk",
    "instability",
    "extreme_move",
)


def _rolling_mean_causal(x: np.ndarray, w: int) -> np.ndarray:
    n = len(x)
    cs = np.cumsum(np.insert(x, 0, 0.0))
    idx = np.arange(n)
    lo = np.maximum(0, idx - w + 1)
    return (cs[idx + 1] - cs[lo]) / np.maximum(idx - lo + 1, 1)


def _rolling_std_causal(x: np.ndarray, w: int) -> np.ndarray:
    m = _rolling_mean_causal(x, w)
    m2 = _rolling_mean_causal(x * x, w)
    return np.sqrt(np.maximum(m2 - m * m, 0.0))


def build_causal_volatility_features(
    o: np.ndarray,
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
) -> tuple[np.ndarray, tuple[str, ...]]:
    """Constrói matriz causal (n, 10) de features de volatilidade (usa apenas <= t)."""
    o = np.asarray(o, dtype=float)
    h = np.asarray(h, dtype=float)
    l = np.asarray(l, dtype=float)
    c = np.asarray(c, dtype=float)
    n = len(c)
    X = np.zeros((n, len(VOLATILITY_FEATURE_NAMES)), dtype=float)
    if n == 0:
        return X, VOLATILITY_FEATURE_NAMES

    ret = np.zeros(n, dtype=float)
    ret[1:] = np.log(np.maximum(c[1:], 1e-12) / np.maximum(c[:-1], 1e-12))
    abs_ret = np.abs(ret)
    rng_rel = np.maximum(h - l, 0.0) / np.maximum(c, 1e-12)

    rv5 = _rolling_std_causal(ret, 5)
    rv15 = _rolling_std_causal(ret, 15)
    rv30 = _rolling_std_causal(ret, 30)
    rv_ratio = rv5 / np.maximum(rv30, 1e-9)

    hl_log_sq = np.log(np.maximum(h, 1e-12) / np.maximum(l, 1e-12)) ** 2
    park15 = np.sqrt(np.maximum(_rolling_mean_causal(hl_log_sq, 15) / (4.0 * np.log(2.0)), 0.0))
    vov15 = _rolling_std_causal(rng_rel, 15)

    atr14 = _rolling_mean_causal(rng_rel, 14)
    atr_rank = np.full(n, 0.5, dtype=float)
    for i in range(1, n):
        lo = max(0, i - 59)
        win = atr14[lo : i + 1]
        atr_rank[i] = float(np.mean(win <= atr14[i]))

    rm20 = _rolling_mean_causal(rng_rel, 20)
    rs20 = _rolling_std_causal(rng_rel, 20)
    rz20 = np.clip((rng_rel - rm20) / np.maximum(rs20, 1e-9), -5.0, 5.0)

    flips = np.zeros(n, dtype=float)
    flips[2:] = ((ret[2:] * ret[1:-1]) < 0).astype(float)
    whipsaw10 = _rolling_mean_causal(flips, 10)

    abs_max10 = np.zeros(n, dtype=float)
    for i in range(n):
        lo = max(0, i - 9)
        abs_max10[i] = float(np.max(abs_ret[lo : i + 1]))

    X[:, 0] = rv5
    X[:, 1] = rv15
    X[:, 2] = rv30
    X[:, 3] = np.clip(rv_ratio, 0.0, 5.0)
    X[:, 4] = park15
    X[:, 5] = vov15
    X[:, 6] = atr_rank
    X[:, 7] = rz20
    X[:, 8] = whipsaw10
    X[:, 9] = abs_max10
    return X, VOLATILITY_FEATURE_NAMES


def build_volatility_targets(
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
    *,
    horizon: int = 5,
) -> dict[str, np.ndarray]:
    """Constrói labels futuros de volatilidade (usados APENAS como y, nunca como features)."""
    h = np.asarray(h, dtype=float)
    l = np.asarray(l, dtype=float)
    c = np.asarray(c, dtype=float)
    n = len(c)
    H = max(2, int(horizon))

    ret = np.zeros(n, dtype=float)
    ret[1:] = np.log(np.maximum(c[1:], 1e-12) / np.maximum(c[:-1], 1e-12))
    rng_rel = np.maximum(h - l, 0.0) / np.maximum(c, 1e-12)
    base_rv = _rolling_std_causal(ret, 20)
    base_atr = _rolling_mean_causal(rng_rel, 14)
    base_vov = _rolling_std_causal(rng_rel, 20)

    targets: dict[str, np.ndarray] = {k: np.full(n, -1, dtype=int) for k in VOLATILITY_TARGET_NAMES}
    for i in range(30, n - H):
        fut_ret = ret[i + 1 : i + 1 + H]
        fut_rng = rng_rel[i + 1 : i + 1 + H]
        fut_rv = float(np.std(fut_ret))
        cur_rv = max(float(base_rv[i]), 1e-9)
        cur_atr = max(float(base_atr[i]), 1e-9)
        cur_vov = max(float(base_vov[i]), 1e-9)

        targets["expansion"][i] = 1 if fut_rv > 1.30 * cur_rv else 0
        targets["contraction"][i] = 1 if fut_rv < 0.70 * cur_rv else 0

        net_disp = abs(float(c[i + H] - c[i])) / max(float(c[i]), 1e-12)
        path_len = float(np.sum(np.abs(fut_ret))) + 1e-12
        efficiency = net_disp / path_len
        targets["sideways_compression"][i] = 1 if (efficiency < 0.30 and float(np.mean(fut_rng)) < cur_atr) else 0

        flips = int(np.sum((fut_ret[1:] * fut_ret[:-1]) < 0))
        targets["reversal_risk"][i] = 1 if flips >= max(1, (H - 1) // 2 + 1) else 0

        fut_vov = float(np.std(fut_rng))
        targets["instability"][i] = 1 if fut_vov > 1.40 * cur_vov else 0

        fut_abs_ret = abs(float(np.log(max(c[i + H], 1e-12) / max(c[i], 1e-12))))
        targets["extreme_move"][i] = 1 if fut_abs_ret > 2.0 * cur_atr else 0

    return targets


@dataclass
class VolatilityForecastModel:
    """Modelo regularizado de previsão de volatilidade (100% não direcional)."""

    target_name: str
    l2_alpha: float = 10.0
    _scaler: StandardScaler | None = None
    _clf: LogisticRegression | None = None
    _base_rate: float = 0.5

    def fit(self, X: np.ndarray, y: np.ndarray) -> "VolatilityForecastModel":
        mask = (y == 0) | (y == 1)
        Xv = X[mask]
        yv = y[mask]
        if len(yv) < 30 or len(np.unique(yv)) < 2:
            self._base_rate = float(np.mean(yv)) if len(yv) > 0 else 0.5
            self._scaler = None
            self._clf = None
            return self
        self._base_rate = float(np.mean(yv))
        sc = StandardScaler()
        Xs = sc.fit_transform(Xv)
        clf = LogisticRegression(C=1.0 / max(self.l2_alpha, 1e-3), max_iter=300)
        clf.fit(Xs, yv)
        self._scaler = sc
        self._clf = clf
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        if self._scaler is None or self._clf is None:
            return np.full(len(X), self._base_rate, dtype=float)
        return self._clf.predict_proba(self._scaler.transform(X))[:, 1]


def evaluate_volatility_predictions(y_true: np.ndarray, probs: np.ndarray, *, threshold: float = 0.5) -> dict[str, Any]:
    """Avalia previsões de volatilidade com AUC, Brier, BSS, precisão e recall."""
    mask = ((y_true == 0) | (y_true == 1)) & np.isfinite(probs)
    yv = y_true[mask].astype(int)
    pv = np.clip(probs[mask].astype(float), 0.0, 1.0)
    n = int(len(yv))
    if n == 0:
        return {"n": 0, "base_rate": None, "auc": None, "brier": None, "bss": None, "precision": None, "recall": None}
    base = float(np.mean(yv))
    brier = float(np.mean((pv - yv) ** 2))
    brier_clim = base * (1.0 - base)
    bss = float(1.0 - brier / brier_clim) if brier_clim > 1e-12 else 0.0
    auc = float(roc_auc_score(yv, pv)) if len(np.unique(yv)) >= 2 else None
    pred = (pv >= threshold).astype(int)
    tp = int(np.sum((pred == 1) & (yv == 1)))
    fp = int(np.sum((pred == 1) & (yv == 0)))
    fn = int(np.sum((pred == 0) & (yv == 1)))
    prec = tp / float(tp + fp) if (tp + fp) > 0 else None
    rec = tp / float(tp + fn) if (tp + fn) > 0 else None
    return {
        "prediction_kind": PREDICTION_KIND,
        "n": n,
        "base_rate": round(base, 5),
        "auc": round(auc, 5) if auc is not None else None,
        "brier": round(brier, 5),
        "bss": round(bss, 5),
        "precision": round(prec, 5) if prec is not None else None,
        "recall": round(rec, 5) if rec is not None else None,
    }
