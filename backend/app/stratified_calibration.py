"""Calibracao estratificada de probabilidades sem vazamento com selecao por validacao (Ciclos 3 e 4).

Ajusta calibracao logistica (Platt) exclusivamente no conjunto de treinamento de cada fold,
estratificada por chave (ativo, timeframe, regime, sessao ou categoria), com encolhimento
empirico (shrinkage) para o calibrador global quando o estrato tem poucos exemplos.
No Ciclo 4, `select_best_calibrator` prefere explicitamente o calibrador global mais simples
sempre que a calibracao estratificada nao comprovar ganho de Brier/ECE na validacao interna.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score


def _safe_logit(p: np.ndarray) -> np.ndarray:
    clipped = np.clip(np.asarray(p, dtype=float), 1e-4, 1.0 - 1e-4)
    return np.log(clipped / (1.0 - clipped))


class StratifiedPlattCalibrator:
    """Calibrador Platt estratificado com shrinkage para o calibrador global do fold."""

    def __init__(
        self,
        *,
        min_stratum_samples: int = 120,
        shrinkage_n: float = 200.0,
        prior_strength: float | None = None,
    ) -> None:
        self.min_stratum_samples = int(max(20, min_stratum_samples))
        eff_shrink = float(prior_strength) if prior_strength is not None else float(shrinkage_n)
        self.shrinkage_n = float(max(1.0, eff_shrink))
        self._global_model: LogisticRegression | None = None
        self._stratum_models: dict[str, tuple[LogisticRegression, int]] = {}
        self._global_base_rate: float = 0.5
        self._fitted: bool = False

    def fit(
        self,
        raw_probs: np.ndarray,
        y_binary: np.ndarray,
        strata: Sequence[str] | np.ndarray | None = None,
    ) -> "StratifiedPlattCalibrator":
        p = np.asarray(raw_probs, dtype=float)
        y = np.asarray(y_binary, dtype=float)
        valid = np.isfinite(p) & ((y == 0.0) | (y == 1.0))
        self._global_model = None
        self._stratum_models = {}
        self._fitted = False

        if int(np.sum(valid)) < 20:
            self._global_base_rate = float(np.mean(y[valid])) if np.any(valid) else 0.5
            self._fitted = True
            return self

        p_v = p[valid]
        y_v = y[valid].astype(int)
        self._global_base_rate = float(np.mean(y_v))

        if len(np.unique(y_v)) >= 2:
            logits = _safe_logit(p_v).reshape(-1, 1)
            g_mod = LogisticRegression(C=1.0, max_iter=200)
            g_mod.fit(logits, y_v)
            self._global_model = g_mod

        if strata is not None:
            s_arr = np.asarray(strata, dtype=object)[valid]
            for key in sorted(set(str(k) for k in s_arr)):
                mask = np.array([str(k) == key for k in s_arr], dtype=bool)
                cnt = int(np.sum(mask))
                if cnt < self.min_stratum_samples:
                    continue
                y_s = y_v[mask]
                if len(np.unique(y_s)) < 2:
                    continue
                logits_s = _safe_logit(p_v[mask]).reshape(-1, 1)
                s_mod = LogisticRegression(C=1.0, max_iter=200)
                s_mod.fit(logits_s, y_s)
                self._stratum_models[key] = (s_mod, cnt)

        self._fitted = True
        return self

    def predict(
        self,
        raw_probs: np.ndarray,
        strata: Sequence[str] | np.ndarray | None = None,
    ) -> np.ndarray:
        p = np.asarray(raw_probs, dtype=float)
        out = np.full(len(p), np.nan, dtype=float)
        if not self._fitted or len(p) == 0:
            return out

        finite = np.isfinite(p)
        if not np.any(finite):
            return out

        # Probabilidade global calibrada
        g_out = np.full(len(p), np.nan, dtype=float)
        if self._global_model is not None:
            g_out[finite] = self._global_model.predict_proba(_safe_logit(p[finite]).reshape(-1, 1))[:, 1]
        else:
            g_out[finite] = np.clip(p[finite], 0.001, 0.999)

        out[:] = g_out
        if strata is not None and self._stratum_models:
            s_arr = [str(k) for k in strata]
            for key, (s_mod, cnt) in self._stratum_models.items():
                idx = np.where(finite & np.array([k == key for k in s_arr], dtype=bool))[0]
                if len(idx) == 0:
                    continue
                s_pred = s_mod.predict_proba(_safe_logit(p[idx]).reshape(-1, 1))[:, 1]
                weight = float(cnt) / (float(cnt) + self.shrinkage_n)
                out[idx] = weight * s_pred + (1.0 - weight) * g_out[idx]

        out[finite] = np.clip(out[finite], 0.001, 0.999)
        return out

    @property
    def fitted_strata(self) -> tuple[str, ...]:
        return tuple(sorted(self._stratum_models.keys()))


def select_best_calibrator(
    raw_probs_train: np.ndarray,
    y_train: np.ndarray,
    strata_train: Sequence[str] | np.ndarray | None,
    raw_probs_val: np.ndarray,
    y_val: np.ndarray,
    strata_val: Sequence[str] | np.ndarray | None,
    *,
    shrinkage_grid: Sequence[float] = (300.0, 600.0, 1200.0),
    min_stratum_samples: int = 200,
    min_brier_gain: float = 1e-4,
    max_ece_regression: float = 0.002,
) -> tuple[StratifiedPlattCalibrator, dict[str, Any]]:
    """Seleciona entre Platt global e estratificado estritamente na validacao interna do fold.

    Prefere o modelo global mais simples sempre que a calibracao estratificada nao comprovar
    ganho de Brier >= min_brier_gain sem degradar ECE acima de max_ece_regression.
    """
    global_cal = StratifiedPlattCalibrator(min_stratum_samples=10**9, shrinkage_n=1e6)
    global_cal.fit(raw_probs_train, y_train, strata=None)
    g_val_probs = global_cal.predict(raw_probs_val, strata=None)
    g_diag = calibration_diagnostics(y_val, g_val_probs, tau=0.51, n_bins=10)

    best_cal = global_cal
    best_mode = "global_platt"
    best_shrink = None
    best_brier = g_diag["brier"]
    best_ece = g_diag["ece"]

    if strata_train is not None and strata_val is not None and best_brier is not None and best_ece is not None:
        g_brier = float(best_brier)
        g_ece = float(best_ece)
        for sh in shrinkage_grid:
            cand = StratifiedPlattCalibrator(min_stratum_samples=min_stratum_samples, shrinkage_n=float(sh))
            cand.fit(raw_probs_train, y_train, strata=strata_train)
            if not cand.fitted_strata:
                continue
            c_probs = cand.predict(raw_probs_val, strata=strata_val)
            c_diag = calibration_diagnostics(y_val, c_probs, tau=0.51, n_bins=10)
            cb = c_diag["brier"]
            ce = c_diag["ece"]
            if cb is None or ce is None:
                continue
            brier_gain = g_brier - float(cb)
            ece_delta = float(ce) - g_ece
            if brier_gain >= float(min_brier_gain) and ece_delta <= float(max_ece_regression):
                if float(cb) < float(best_brier):
                    best_cal = cand
                    best_mode = f"stratified_shrink_{int(sh)}"
                    best_shrink = float(sh)
                    best_brier = float(cb)
                    best_ece = float(ce)

    return best_cal, {
        "selected_mode": best_mode,
        "selected_shrinkage": best_shrink,
        "global_val_brier": g_diag["brier"],
        "global_val_ece": g_diag["ece"],
        "selected_val_brier": best_brier,
        "selected_val_ece": best_ece,
    }


def calibration_diagnostics(
    y_true: np.ndarray,
    probs: np.ndarray,
    *,
    tau: float = 0.55,
    n_bins: int = 10,
) -> dict[str, Any]:
    """Calcula Brier, ECE, curva de calibracao, precisao, recall e AUC em dados OOS."""
    y = np.asarray(y_true, dtype=float)
    p = np.asarray(probs, dtype=float)
    valid = np.isfinite(p) & ((y == 0.0) | (y == 1.0))
    n = int(np.sum(valid))
    if n == 0:
        return {
            "n": 0,
            "brier": None,
            "ece": None,
            "auc": None,
            "precision": None,
            "recall": None,
            "curve": [],
        }

    yv = y[valid]
    pv = np.clip(p[valid], 0.0, 1.0)
    brier = float(np.mean((pv - yv) ** 2))
    auc = float(roc_auc_score(yv, pv)) if len(np.unique(yv)) >= 2 else None

    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    curve: list[dict[str, Any]] = []
    for i in range(n_bins):
        mask = (pv >= bins[i]) & (pv <= bins[i + 1]) if i == n_bins - 1 else (pv >= bins[i]) & (pv < bins[i + 1])
        cnt = int(np.sum(mask))
        if cnt == 0:
            continue
        mp = float(np.mean(pv[mask]))
        er = float(np.mean(yv[mask]))
        ece += (cnt / float(n)) * abs(er - mp)
        curve.append({
            "bin_lo": round(float(bins[i]), 3),
            "bin_hi": round(float(bins[i + 1]), 3),
            "count": cnt,
            "mean_pred": round(mp, 5),
            "empirical_rate": round(er, 5),
        })

    # Precisao e recall direcionais (UP >= tau, DOWN <= 1-tau)
    pred_up = pv >= float(tau)
    pred_dn = pv <= (1.0 - float(tau))
    called = pred_up | pred_dn
    tp = int(np.sum((pred_up & (yv == 1.0)) | (pred_dn & (yv == 0.0))))
    n_called = int(np.sum(called))
    precision = round(tp / n_called, 5) if n_called > 0 else None
    recall = round(tp / n, 5) if n > 0 else None

    return {
        "n": n,
        "brier": round(brier, 6),
        "ece": round(ece, 6),
        "auc": None if auc is None or not math.isfinite(auc) else round(auc, 5),
        "precision": precision,
        "recall": recall,
        "curve": curve,
    }
