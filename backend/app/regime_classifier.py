"""Detecção Estritamente Causal de 9 Regimes e Transições (Ciclo 31 — TITAN VISION AI).

Estados cobertos:
1. TENDENCIA_ALTA
2. TENDENCIA_BAIXA
3. MERCADO_LATERAL
4. ALTA_VOLATILIDADE
5. BAIXA_VOLATILIDADE
6. COMPRESSAO
7. EXPANSAO
8. REVERSAO
9. TRANSICAO_DE_REGIME

Princípio inegociável: se a classificação estiver incerta (is_uncertain=True), produzir AGUARDAR.
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

REGIME_STATES_9: tuple[str, ...] = (
    "TENDENCIA_ALTA",
    "TENDENCIA_BAIXA",
    "MERCADO_LATERAL",
    "ALTA_VOLATILIDADE",
    "BAIXA_VOLATILIDADE",
    "COMPRESSAO",
    "EXPANSAO",
    "REVERSAO",
    "TRANSICAO_DE_REGIME",
)


def classify_regime_rule_based(
    X: np.ndarray,
    feature_names: Sequence[str],
    *,
    uncertainty_threshold: float = 0.55,
) -> dict[str, Any]:
    """Classificador causal baseado em regras para os 9 regimes de mercado."""
    mat = np.asarray(X, dtype=np.float64)
    n = len(mat)
    name_to_idx = {str(nm): i for i, nm in enumerate(feature_names)}

    def _col(nm: str, default: float = 0.0) -> np.ndarray:
        idx = name_to_idx.get(nm)
        if idx is None:
            return np.full(n, default, dtype=np.float64)
        return mat[:, idx]

    slope_10 = _col("slope_10")
    slope_accel = _col("slope_accel_5_15")
    rvol_30 = _col("rvol_30")
    vol_ratio = _col("vol_comp_exp_ratio", default=1.0)
    dir_pers = _col("dir_persistence_5")
    vel_delta = _col("velocity_delta_3")
    vol_trans_z = _col("vol_transition_zscore")
    ret_3 = _col("ret_3")

    # Normalized causal trend strength using causal rvol_30
    trend_z = slope_10 / (rvol_30 + 1e-6)

    # Expanding causal median of rvol_30 for high/low vol tagging (no lookahead!)
    rvol_running_med = np.maximum(np.cumsum(rvol_30) / np.arange(1, n + 1), 1e-6)
    high_vol_mask = rvol_30 > (1.35 * rvol_running_med)
    low_vol_mask = rvol_30 < (0.70 * rvol_running_med)
    comp_mask = vol_ratio < 0.72
    exp_mask = vol_ratio > 1.32
    trans_mask = np.abs(vol_trans_z) >= 1.65
    rev_mask = (
        ((trend_z > 0.25) & (vel_delta < -0.5 * rvol_30) & (ret_3 < 0.0))
        | ((trend_z < -0.25) & (vel_delta > 0.5 * rvol_30) & (ret_3 > 0.0))
        | ((np.abs(slope_accel) > 0.35 * rvol_30) & (slope_10 * slope_accel < 0.0))
    )
    up_trend_mask = (trend_z > 0.22) & (dir_pers >= 0.20)
    dn_trend_mask = (trend_z < -0.22) & (dir_pers <= -0.20)

    primary = np.full(n, "MERCADO_LATERAL", dtype=object)
    confidence = np.full(n, 0.50, dtype=np.float64)
    active_tags: list[tuple[str, ...]] = []

    for i in range(n):
        tags: list[str] = []
        if up_trend_mask[i]:
            tags.append("TENDENCIA_ALTA")
        if dn_trend_mask[i]:
            tags.append("TENDENCIA_BAIXA")
        if not up_trend_mask[i] and not dn_trend_mask[i]:
            tags.append("MERCADO_LATERAL")
        if high_vol_mask[i]:
            tags.append("ALTA_VOLATILIDADE")
        if low_vol_mask[i]:
            tags.append("BAIXA_VOLATILIDADE")
        if comp_mask[i]:
            tags.append("COMPRESSAO")
        if exp_mask[i]:
            tags.append("EXPANSAO")
        if rev_mask[i]:
            tags.append("REVERSAO")
        if trans_mask[i]:
            tags.append("TRANSICAO_DE_REGIME")

        # Resolve primary regime + causal confidence
        if trans_mask[i]:
            p_reg = "TRANSICAO_DE_REGIME"
            conf = min(0.85, 0.45 + 0.12 * min(3.0, abs(float(vol_trans_z[i]))))
        elif rev_mask[i]:
            p_reg = "REVERSAO"
            conf = 0.52  # Reversals are inherently noisy/uncertain unless strong
        elif up_trend_mask[i]:
            p_reg = "TENDENCIA_ALTA"
            conf = min(0.95, 0.50 + 0.25 * min(1.8, abs(float(trend_z[i]))))
        elif dn_trend_mask[i]:
            p_reg = "TENDENCIA_BAIXA"
            conf = min(0.95, 0.50 + 0.25 * min(1.8, abs(float(trend_z[i]))))
        elif comp_mask[i]:
            p_reg = "COMPRESSAO"
            conf = min(0.90, 0.55 + 0.35 * max(0.0, 0.72 - float(vol_ratio[i])))
        elif exp_mask[i]:
            p_reg = "EXPANSAO"
            conf = min(0.90, 0.55 + 0.20 * min(1.5, float(vol_ratio[i]) - 1.32))
        elif high_vol_mask[i]:
            p_reg = "ALTA_VOLATILIDADE"
            conf = 0.60
        elif low_vol_mask[i]:
            p_reg = "BAIXA_VOLATILIDADE"
            conf = 0.60
        else:
            p_reg = "MERCADO_LATERAL"
            conf = max(0.45, 0.72 - abs(float(trend_z[i])))

        # Penalize confidence on explicit regime transition or reversal conflict
        if trans_mask[i] and (up_trend_mask[i] or dn_trend_mask[i]):
            conf = min(conf, 0.50)

        primary[i] = p_reg
        confidence[i] = round(float(np.clip(conf, 0.0, 1.0)), 6)
        active_tags.append(tuple(tags))

    is_uncertain = (confidence < float(uncertainty_threshold)) | (primary == "TRANSICAO_DE_REGIME")
    recommended_action = np.where(is_uncertain, "AGUARDAR", "EVALUATE")

    return {
        "primary_regime": primary,
        "active_tags": active_tags,
        "confidence": confidence,
        "is_uncertain": is_uncertain,
        "recommended_action": recommended_action,
    }


class CausalStatisticalRegimeClassifier:
    """Classificador estatístico causal (LogisticRegression L2) ajustado exclusivamente no treino."""

    def __init__(self, uncertainty_threshold: float = 0.55, C: float = 0.5) -> None:
        self.uncertainty_threshold = float(uncertainty_threshold)
        self.C = float(C)
        self._scaler = StandardScaler()
        self._model = LogisticRegression(C=self.C, max_iter=300, random_state=42)
        self._fitted = False
        self._classes: np.ndarray = np.array([], dtype=object)

    def fit(self, X_train: np.ndarray, y_regime_train: np.ndarray) -> "CausalStatisticalRegimeClassifier":
        X = np.asarray(X_train, dtype=np.float64)
        y = np.asarray(y_regime_train, dtype=object)
        uniq = np.unique(y)
        if len(X) < 30 or len(uniq) < 2:
            self._fitted = False
            return self
        Xs = self._scaler.fit_transform(np.where(np.isfinite(X), X, 0.0))
        self._model.fit(Xs, y)
        self._classes = np.asarray(self._model.classes_, dtype=object)
        self._fitted = True
        return self

    def predict(self, X_test: np.ndarray) -> dict[str, Any]:
        X = np.asarray(X_test, dtype=np.float64)
        n = len(X)
        if not self._fitted or n == 0:
            return {
                "primary_regime": np.full(n, "TRANSICAO_DE_REGIME", dtype=object),
                "confidence": np.zeros(n, dtype=np.float64),
                "is_uncertain": np.ones(n, dtype=bool),
                "recommended_action": np.full(n, "AGUARDAR", dtype=object),
            }
        Xs = self._scaler.transform(np.where(np.isfinite(X), X, 0.0))
        probs = self._model.predict_proba(Xs)
        best_idx = np.argmax(probs, axis=1)
        conf = probs[np.arange(n), best_idx]
        primary = self._classes[best_idx]
        is_uncertain = (conf < self.uncertainty_threshold) | (primary == "TRANSICAO_DE_REGIME")
        recommended_action = np.where(is_uncertain, "AGUARDAR", "EVALUATE")
        return {
            "primary_regime": primary,
            "confidence": np.round(conf, 6),
            "is_uncertain": is_uncertain,
            "recommended_action": recommended_action,
        }


def evaluate_regime_dynamics(
    primary_regimes: Sequence[str] | np.ndarray,
    *,
    is_uncertain: Sequence[bool] | np.ndarray | None = None,
) -> dict[str, Any]:
    """Mede transições, persistência média, estabilidade e taxa de incerteza (-> AGUARDAR)."""
    arr = np.asarray(primary_regimes, dtype=object)
    n = len(arr)
    if n == 0:
        return {
            "n_bars": 0,
            "transition_count": 0,
            "transition_rate": 0.0,
            "mean_persistence_bars": 0.0,
            "stability_score": 0.0,
            "uncertain_rate": 0.0,
            "distribution": {},
        }
    transitions = int(np.sum(arr[1:] != arr[:-1])) if n > 1 else 0
    transition_rate = float(transitions / max(1, n - 1))
    mean_persistence = float(n / (transitions + 1))
    stability_score = round(1.0 - transition_rate, 6)

    dist: dict[str, float] = {}
    uniq, counts = np.unique(arr, return_counts=True)
    for u, c in zip(uniq, counts):
        dist[str(u)] = round(float(c / n * 100.0), 3)

    unc_rate = 0.0
    if is_uncertain is not None:
        unc_rate = round(float(np.mean(np.asarray(is_uncertain, dtype=bool))), 6)

    return {
        "n_bars": n,
        "transition_count": transitions,
        "transition_rate": round(transition_rate, 6),
        "mean_persistence_bars": round(mean_persistence, 3),
        "stability_score": stability_score,
        "uncertain_rate": unc_rate,
        "distribution_pct": dist,
    }
