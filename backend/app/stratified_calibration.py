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


class HierarchicalShrinkageCalibrator:
    """Calibrador hierárquico com shrinkage Empirical-Bayes (Ciclo 47).

    Combina calibração global com estratos por:
    - timeframe (M1/M5/M15)
    - (asset, timeframe)
    - (asset, timeframe, regime)
    - (asset, timeframe, regime, hour_bucket)

    Cada nível sofre shrinkage w = n / (n + prior_strength) em direção ao nível pai,
    evitando sobreajuste em amostras pequenas.
    """

    def __init__(self, *, prior_strength: float = 200.0, min_stratum_samples: int = 30) -> None:
        self.prior_strength = float(max(prior_strength, 1.0))
        self.min_stratum_samples = int(max(min_stratum_samples, 10))
        self._global_a: float = 1.0
        self._global_b: float = 0.0
        self._strata_params: dict[tuple[str, ...], tuple[float, float, int]] = {}

    @staticmethod
    def _fit_platt_pair(logits: np.ndarray, y: np.ndarray) -> tuple[float, float]:
        if len(y) < 10 or len(np.unique(y)) < 2:
            rate = float(np.clip(np.mean(y) if len(y) else 0.5, 1e-4, 1.0 - 1e-4))
            return 0.0, float(np.log(rate / (1.0 - rate)))
        clf = LogisticRegression(C=0.5, max_iter=200)
        clf.fit(logits.reshape(-1, 1), y.astype(int))
        return float(clf.coef_[0, 0]), float(clf.intercept_[0])

    @staticmethod
    def _hour_bucket(hour: int) -> str:
        h = int(hour) % 24
        return f"H{(h // 4) * 4:02d}"

    def fit(
        self,
        probs: np.ndarray,
        y_true: np.ndarray,
        *,
        assets: Sequence[str],
        timeframes: Sequence[str],
        regimes: Sequence[str],
        hours: Sequence[int],
    ) -> "HierarchicalShrinkageCalibrator":
        p = np.asarray(probs, dtype=float)
        y = np.asarray(y_true, dtype=float)
        valid = np.isfinite(p) & ((y == 0.0) | (y == 1.0))
        logits = _safe_logit(p[valid])
        yv = y[valid]
        self._global_a, self._global_b = self._fit_platt_pair(logits, yv)
        self._strata_params = {}

        a_arr = [str(assets[i]) for i in range(len(p)) if valid[i]]
        tf_arr = [str(timeframes[i]) for i in range(len(p)) if valid[i]]
        rg_arr = [str(regimes[i]) for i in range(len(p)) if valid[i]]
        hr_arr = [self._hour_bucket(int(hours[i])) for i in range(len(p)) if valid[i]]

        # Agrupa indices por nivel hierarquico
        buckets: dict[tuple[str, ...], list[int]] = {}
        for i in range(len(yv)):
            keys = (
                ("TF", tf_arr[i]),
                ("ATF", a_arr[i], tf_arr[i]),
                ("ATFR", a_arr[i], tf_arr[i], rg_arr[i]),
                ("ATFRH", a_arr[i], tf_arr[i], rg_arr[i], hr_arr[i]),
            )
            for k in keys:
                buckets.setdefault(k, []).append(i)

        for key, idxs in buckets.items():
            if len(idxs) < self.min_stratum_samples:
                continue
            sub_l = logits[idxs]
            sub_y = yv[idxs]
            a_loc, b_loc = self._fit_platt_pair(sub_l, sub_y)
            self._strata_params[key] = (a_loc, b_loc, len(idxs))
        return self

    def _shrunk_params(self, asset: str, timeframe: str, regime: str, hour: int) -> tuple[float, float]:
        a_cur, b_cur = self._global_a, self._global_b
        hb = self._hour_bucket(hour)
        chain = (
            ("TF", str(timeframe)),
            ("ATF", str(asset), str(timeframe)),
            ("ATFR", str(asset), str(timeframe), str(regime)),
            ("ATFRH", str(asset), str(timeframe), str(regime), hb),
        )
        for key in chain:
            entry = self._strata_params.get(key)
            if entry is None:
                continue
            a_loc, b_loc, n_loc = entry
            w = n_loc / (n_loc + self.prior_strength)
            a_cur = w * a_loc + (1.0 - w) * a_cur
            b_cur = w * b_loc + (1.0 - w) * b_cur
        return a_cur, b_cur

    def predict(
        self,
        probs: np.ndarray,
        *,
        assets: Sequence[str],
        timeframes: Sequence[str],
        regimes: Sequence[str],
        hours: Sequence[int],
    ) -> np.ndarray:
        p = np.asarray(probs, dtype=float)
        logits = _safe_logit(p)
        out = np.empty(len(p), dtype=float)
        for i in range(len(p)):
            a, b = self._shrunk_params(assets[i], timeframes[i], regimes[i], int(hours[i]))
            z = float(np.clip(a * logits[i] + b, -20.0, 20.0))
            out[i] = 1.0 / (1.0 + math.exp(-z))
        return out


# =====================================================================
# CICLO 86 — MONITORAMENTO DE QUALIDADE DE CALIBRACAO E 6 ALERTAS
# =====================================================================

CALIBRATION_ALERT_CODES: tuple[str, ...] = (
    "INSUFFICIENT_SAMPLE",
    "CALIBRATION_DRIFT",
    "HIGH_ECE",
    "DEGRADED_BRIER",
    "UNSTABLE_CALIBRATION",
    "OUT_OF_DOMAIN_DISTRIBUTION",
)


def _compute_ece_and_brier(probs: np.ndarray, y_true: np.ndarray, n_bins: int = 10) -> tuple[float, float]:
    p = np.asarray(probs, dtype=float)
    y = np.asarray(y_true, dtype=float)
    valid = np.isfinite(p) & ((y == 0.0) | (y == 1.0))
    if not np.any(valid):
        return 1.0, 1.0
    pv = np.clip(p[valid], 0.0, 1.0)
    yv = y[valid]
    brier = float(np.mean((pv - yv) ** 2))
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = len(pv)
    for b in range(n_bins):
        lo, hi = edges[b], edges[b + 1]
        mask = (pv >= lo) & (pv <= hi if b == n_bins - 1 else pv < hi)
        cnt = int(np.sum(mask))
        if cnt > 0:
            ece += (cnt / n) * abs(float(np.mean(pv[mask])) - float(np.mean(yv[mask])))
    return float(ece), brier


def evaluate_calibration_alerts(
    probs: Sequence[float] | np.ndarray,
    y_true: Sequence[float] | np.ndarray,
    *,
    min_samples: int = 100,
    max_ece: float = 0.03,
    max_brier: float = 0.255,
    baseline_ece: float | None = None,
    baseline_brier: float | None = None,
    max_ece_drift: float = 0.015,
    max_brier_drift: float = 0.008,
    fold_eces: Sequence[float] | None = None,
    fold_briers: Sequence[float] | None = None,
    max_fold_ece_std: float = 0.015,
    max_fold_brier_std: float = 0.008,
    train_domain_probs: Sequence[float] | np.ndarray | None = None,
    max_domain_z: float = 3.0,
    max_ood_fraction: float = 0.10,
) -> dict[str, Any]:
    """Avalia os 6 alertas obrigatorios do Ciclo 86 e forca AGUARDAR se a confiabilidade falhar.

    Uma probabilidade bem calibrada nunca e apresentada como previsao lucrativa.
    """
    p = np.asarray(probs, dtype=float)
    y = np.asarray(y_true, dtype=float)
    valid = np.isfinite(p) & ((y == 0.0) | (y == 1.0))
    n_valid = int(np.sum(valid))

    alerts: list[dict[str, Any]] = []
    ece, brier = _compute_ece_and_brier(p, y)

    # 1. INSUFFICIENT_SAMPLE
    if n_valid < int(min_samples):
        alerts.append(
            {
                "code": "INSUFFICIENT_SAMPLE",
                "value": n_valid,
                "threshold": int(min_samples),
                "message": f"Amostra insuficiente para calibracao confiavel ({n_valid} < {min_samples}).",
            }
        )

    # 2. CALIBRATION_DRIFT
    ece_drift = None if baseline_ece is None else float(ece - float(baseline_ece))
    brier_drift = None if baseline_brier is None else float(brier - float(baseline_brier))
    if (ece_drift is not None and ece_drift > max_ece_drift) or (
        brier_drift is not None and brier_drift > max_brier_drift
    ):
        alerts.append(
            {
                "code": "CALIBRATION_DRIFT",
                "ece_drift": round(ece_drift, 6) if ece_drift is not None else None,
                "brier_drift": round(brier_drift, 6) if brier_drift is not None else None,
                "thresholds": {"max_ece_drift": max_ece_drift, "max_brier_drift": max_brier_drift},
                "message": "Deriva de calibracao detectada em relacao a referencia historica.",
            }
        )

    # 3. HIGH_ECE
    if ece > max_ece:
        alerts.append(
            {
                "code": "HIGH_ECE",
                "value": round(ece, 6),
                "threshold": max_ece,
                "message": f"ECE elevado ({ece:.5f} > {max_ece:.5f}).",
            }
        )

    # 4. DEGRADED_BRIER
    if brier > max_brier or (brier_drift is not None and brier_drift > max_brier_drift):
        alerts.append(
            {
                "code": "DEGRADED_BRIER",
                "value": round(brier, 6),
                "threshold": max_brier,
                "message": f"Brier Score deteriorado ({brier:.5f} > {max_brier:.5f}).",
            }
        )

    # 5. UNSTABLE_CALIBRATION
    fold_ece_std = float(np.std(fold_eces)) if fold_eces and len(fold_eces) >= 2 else 0.0
    fold_brier_std = float(np.std(fold_briers)) if fold_briers and len(fold_briers) >= 2 else 0.0
    if fold_ece_std > max_fold_ece_std or fold_brier_std > max_fold_brier_std:
        alerts.append(
            {
                "code": "UNSTABLE_CALIBRATION",
                "fold_ece_std": round(fold_ece_std, 6),
                "fold_brier_std": round(fold_brier_std, 6),
                "thresholds": {
                    "max_fold_ece_std": max_fold_ece_std,
                    "max_fold_brier_std": max_fold_brier_std,
                },
                "message": "Instabilidade de calibracao entre folds.",
            }
        )

    # 6. OUT_OF_DOMAIN_DISTRIBUTION
    ood_fraction = 0.0
    domain_z = 0.0
    if train_domain_probs is not None and n_valid > 0:
        tp = np.asarray(train_domain_probs, dtype=float)
        tp = tp[np.isfinite(tp)]
        if len(tp) >= 10:
            pv = p[valid]
            t_min, t_max = float(np.min(tp)), float(np.max(tp))
            t_mean, t_std = float(np.mean(tp)), max(float(np.std(tp)), 1e-6)
            ood_fraction = float(np.mean((pv < t_min) | (pv > t_max)))
            domain_z = abs(float(np.mean(pv)) - t_mean) / t_std
            if ood_fraction > max_ood_fraction or domain_z > max_domain_z:
                alerts.append(
                    {
                        "code": "OUT_OF_DOMAIN_DISTRIBUTION",
                        "ood_fraction": round(ood_fraction, 6),
                        "domain_z": round(domain_z, 6),
                        "thresholds": {
                            "max_ood_fraction": max_ood_fraction,
                            "max_domain_z": max_domain_z,
                        },
                        "message": "Distribuicao de probabilidades fora do dominio observado no treino.",
                    }
                )

    reliable = len(alerts) == 0
    return {
        "reliable": reliable,
        "decision": "AGUARDAR" if not reliable else "CALIBRATION_OK_NO_EDGE_IMPLIED",
        "profitable_edge_implied": False,
        "alert_codes": [a["code"] for a in alerts],
        "alerts": alerts,
        "metrics": {
            "n_valid": n_valid,
            "ece": round(ece, 6),
            "brier": round(brier, 6),
            "ece_drift": round(ece_drift, 6) if ece_drift is not None else None,
            "brier_drift": round(brier_drift, 6) if brier_drift is not None else None,
            "fold_ece_std": round(fold_ece_std, 6),
            "fold_brier_std": round(fold_brier_std, 6),
            "ood_fraction": round(ood_fraction, 6),
            "domain_z": round(domain_z, 6),
        },
    }


class CalibrationQualityMonitor:
    """Monitor stateful leve para qualidade de calibracao (Ciclo 86)."""

    def __init__(
        self,
        *,
        min_samples: int = 100,
        max_ece: float = 0.03,
        max_brier: float = 0.255,
        max_ece_drift: float = 0.015,
        max_brier_drift: float = 0.008,
        max_fold_ece_std: float = 0.015,
        max_fold_brier_std: float = 0.008,
    ) -> None:
        self.min_samples = min_samples
        self.max_ece = max_ece
        self.max_brier = max_brier
        self.max_ece_drift = max_ece_drift
        self.max_brier_drift = max_brier_drift
        self.max_fold_ece_std = max_fold_ece_std
        self.max_fold_brier_std = max_fold_brier_std
        self.baseline_ece: float | None = None
        self.baseline_brier: float | None = None
        self.train_domain_probs: np.ndarray | None = None

    def set_baseline(self, probs: Sequence[float] | np.ndarray, y_true: Sequence[float] | np.ndarray) -> dict[str, float]:
        ece, brier = _compute_ece_and_brier(np.asarray(probs, dtype=float), np.asarray(y_true, dtype=float))
        self.baseline_ece = ece
        self.baseline_brier = brier
        self.train_domain_probs = np.asarray(probs, dtype=float).copy()
        return {"baseline_ece": round(ece, 6), "baseline_brier": round(brier, 6)}

    def evaluate(
        self,
        probs: Sequence[float] | np.ndarray,
        y_true: Sequence[float] | np.ndarray,
        *,
        fold_eces: Sequence[float] | None = None,
        fold_briers: Sequence[float] | None = None,
    ) -> dict[str, Any]:
        return evaluate_calibration_alerts(
            probs,
            y_true,
            min_samples=self.min_samples,
            max_ece=self.max_ece,
            max_brier=self.max_brier,
            baseline_ece=self.baseline_ece,
            baseline_brier=self.baseline_brier,
            max_ece_drift=self.max_ece_drift,
            max_brier_drift=self.max_brier_drift,
            fold_eces=fold_eces,
            fold_briers=fold_briers,
            max_fold_ece_std=self.max_fold_ece_std,
            max_fold_brier_std=self.max_fold_brier_std,
            train_domain_probs=self.train_domain_probs,
        )
