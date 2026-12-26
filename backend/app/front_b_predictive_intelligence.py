"""TITAN VISION AI — Frente B: Inteligencia Preditiva (Abstencao Seletiva, Calibracao de Incerteza e Regimes de LOSS).

Modulo estritamente offline/diagnostico, 100% causal, deterministico e fail-closed,
avaliando tres pilares independentes em M1, M5 e M15 sobre dados historicos permitidos
(dev < 43.586, DEV_CUTOFF_MS = 1797021420000), sem tocar no holdout congelado.

Pilares:
1. Calibracao de Incerteza (UncertaintyCalibrator):
   - Ajustada estritamente dentro de cada fold de treino do Purged Walk-Forward
     (split interno treino-base / treino-calibracao, zero vazamento do fold de teste).
   - Compara probabilidade bruta vs Platt (sigmoide logistica), Temperature Scaling e
     Beta/Bin Shrinkage com suavizacao de Laplace.
   - Estima incerteza epistemica + amostral (p_std, p_lcb_95, p_ucb_95) e mede
     Brier, BSS, Log-Loss, ECE (10 bins), MCE e cobertura empirica do intervalo 95%.

2. Deteccao Causal de Regimes de LOSS (CausalLossRegimeDetector):
   - Detector online estritamente causal usando apenas barras <= t e resultados
     liquidados <= t - horizon (nunca t nem futuro).
   - Combina EWMA de taxa de perda, sequencia de perdas (loss_streak), CUSUM/Page-Hinkley
     para desvio ascendente de perda e choque ex-ante de volatilidade / compressao / whipsaw.
   - Classifica em FAVORABLE, NEUTRAL ou ADVERSE_LOSS_REGIME (fail-closed no warmup).
   - Inclui teste estrito anti-vazamento (perturbacao futura => max_diff == 0.0).

3. Abstencao Seletiva Anti-Loss (SelectiveAbstentionGate):
   - Integra probabilidade calibrada, limite inferior de incerteza (p_lcb_95) e regime causal
     para decidir OPERATE_CANDIDATE vs ABSTAIN_AGUARDAR.
   - Rejeita colapso de cobertura (< 1% ou n < 30), mede reducao de taxa de perda, WR,
     EV80, EV_LCB_95 (Moving Block Bootstrap) e aplica correcoes BH/FDR e Bonferroni.

TRAVAS INEGOCIAVEIS:
- REAL_ORDERS = 0
- LIVE_EXECUTION = "DISABLED"
- HOLDOUT_STATUS = "FROZEN_AND_UNTOUCHED"
- LIVE_COLLECTION_ENABLED = False
- LIVE_BROKER_CONNECTION_ENABLED = False
- SYNTHETIC_DATA = "PROHIBITED"
- MARTINGALE_POLICY = "1.0x_HARD_BLOCKED"
- OPERATIONAL_DECISION = "AGUARDAR"
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from .architecture_registry import (
    EXPERIMENTAL_PROFILE_MINIMAL_FROZEN,
    extract_minimal_causal_features,
)
from .frontier_signal_investigation import (
    BREAKEVEN_WIN_RATE_80,
    DEFAULT_PAYOUT,
    MIN_OPERATIONAL_COVERAGE,
    MIN_OPERATIONAL_SAMPLES,
    apply_multiple_testing_corrections,
    compute_brier_skill_score,
    moving_block_bootstrap_ev_lcb,
)
from .prospective_validation_protocol import DEV_CUT_INDEX, DEV_CUTOFF_MS

FRONT_B_MODE: str = "OFFLINE_DIAGNOSTIC_ONLY"
REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
HOLDOUT_STATUS: str = "FROZEN_AND_UNTOUCHED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE_POLICY: str = "1.0x_HARD_BLOCKED"
OPERATIONAL_DECISION: str = "AGUARDAR"

REGIME_FAVORABLE: str = "FAVORABLE"
REGIME_NEUTRAL: str = "NEUTRAL"
REGIME_ADVERSE: str = "ADVERSE_LOSS_REGIME"

DECISION_CANDIDATE: str = "OPERATE_CANDIDATE"
DECISION_ABSTAIN: str = "ABSTAIN_AGUARDAR"

SUPPORTED_TIMEFRAMES: tuple[str, ...] = ("M1", "M5", "M15")
TIMEFRAME_MINUTES: dict[str, int] = {"M1": 1, "M5": 5, "M15": 15}


def _clip_prob(p: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    return np.clip(np.asarray(p, dtype=float), eps, 1.0 - eps)


def _logit(p: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    pc = _clip_prob(p, eps=eps)
    return np.log(pc / (1.0 - pc))


def _sigmoid(z: np.ndarray) -> np.ndarray:
    zc = np.clip(np.asarray(z, dtype=float), -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-zc))


# =====================================================================
# CARREGAMENTO DEV-ONLY E AGREGACAO CAUSAL M1 / M5 / M15
# =====================================================================


def load_dev_m1_csv(
    csv_path: str | Path,
    *,
    max_rows: int = DEV_CUT_INDEX,
    cutoff_ms: int = DEV_CUTOFF_MS,
) -> dict[str, np.ndarray]:
    """Carrega apenas a fatia dev permitida (idx < 43586 e t < DEV_CUTOFF_MS).

    Fail-closed: qualquer tentativa de ultrapassar DEV_CUT_INDEX ou DEV_CUTOFF_MS e bloqueada.
    """
    eff_max_rows = min(int(max_rows), int(DEV_CUT_INDEX))
    eff_cutoff_ms = min(int(cutoff_ms), int(DEV_CUTOFF_MS))
    t_list: list[int] = []
    o_list: list[float] = []
    h_list: list[float] = []
    l_list: list[float] = []
    c_list: list[float] = []
    v_list: list[float] = []

    with Path(csv_path).open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for idx, row in enumerate(reader):
            if idx >= eff_max_rows:
                break
            ts = int(float(row["t"]))
            if ts >= eff_cutoff_ms:
                break
            t_list.append(ts)
            o_list.append(float(row["o"]))
            h_list.append(float(row["h"]))
            l_list.append(float(row["l"]))
            c_list.append(float(row["c"]))
            v_list.append(float(row.get("v", 0.0) or 0.0))

    return {
        "t": np.asarray(t_list, dtype=np.int64),
        "o": np.asarray(o_list, dtype=float),
        "h": np.asarray(h_list, dtype=float),
        "l": np.asarray(l_list, dtype=float),
        "c": np.asarray(c_list, dtype=float),
        "v": np.asarray(v_list, dtype=float),
    }


def aggregate_m1_to_timeframe(
    m1_data: Mapping[str, np.ndarray],
    timeframe: str,
) -> dict[str, np.ndarray]:
    """Agrega barras M1 em M1, M5 ou M15 usando buckets semiabertos [k*step, (k+1)*step).

    Apenas buckets completos (exatamente 'minutes' barras M1) sao retidos para evitar
    candles parciais ou sinteticos.
    """
    tf = str(timeframe).upper()
    if tf not in TIMEFRAME_MINUTES:
        raise ValueError(f"Timeframe nao suportado: {timeframe}")
    minutes = TIMEFRAME_MINUTES[tf]
    if minutes == 1:
        return {k: np.asarray(v).copy() for k, v in m1_data.items()}

    t = np.asarray(m1_data["t"], dtype=np.int64)
    o = np.asarray(m1_data["o"], dtype=float)
    h = np.asarray(m1_data["h"], dtype=float)
    l = np.asarray(m1_data["l"], dtype=float)
    c = np.asarray(m1_data["c"], dtype=float)
    v = np.asarray(m1_data["v"], dtype=float)
    n = len(t)
    if n == 0:
        return {k: np.asarray([], dtype=np.int64 if k == "t" else float) for k in ("t", "o", "h", "l", "c", "v")}

    step_ms = int(minutes * 60_000)
    buckets = (t // step_ms) * step_ms

    out_t: list[int] = []
    out_o: list[float] = []
    out_h: list[float] = []
    out_l: list[float] = []
    out_c: list[float] = []
    out_v: list[float] = []

    i = 0
    while i < n:
        b = int(buckets[i])
        j = i + 1
        while j < n and int(buckets[j]) == b:
            j += 1
        count = j - i
        if count == minutes:
            out_t.append(b)
            out_o.append(float(o[i]))
            out_h.append(float(np.max(h[i:j])))
            out_l.append(float(np.min(l[i:j])))
            out_c.append(float(c[j - 1]))
            out_v.append(float(np.sum(v[i:j])))
        i = j

    return {
        "t": np.asarray(out_t, dtype=np.int64),
        "o": np.asarray(out_o, dtype=float),
        "h": np.asarray(out_h, dtype=float),
        "l": np.asarray(out_l, dtype=float),
        "c": np.asarray(out_c, dtype=float),
        "v": np.asarray(out_v, dtype=float),
    }


def build_directional_targets(close_arr: np.ndarray, horizon: int = 1) -> np.ndarray:
    """Constroi alvo binario direcional estritamente futuro: 1 se c[t+h] > c[t], 0 se c[t+h] < c[t], NaN em empate/borda."""
    c = np.asarray(close_arr, dtype=float)
    n = len(c)
    y = np.full(n, np.nan, dtype=float)
    h = int(horizon)
    if h <= 0 or n <= h:
        return y
    diff = c[h:] - c[:-h]
    y[:-h] = np.where(diff > 0.0, 1.0, np.where(diff < 0.0, 0.0, np.nan))
    return y


def purged_walk_forward_splits(
    n: int,
    *,
    n_folds: int = 4,
    embargo_bars: int = 5,
    min_train_bars: int = 200,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Gera splits cronologicos expansivos com embargo/purga entre treino e teste."""
    n_total = int(n)
    k = max(1, int(n_folds))
    embargo = max(1, int(embargo_bars))
    block = n_total // (k + 1)
    if block < 50:
        return []
    splits: list[tuple[np.ndarray, np.ndarray]] = []
    for fold in range(k):
        test_start = (fold + 1) * block
        test_end = n_total if fold == k - 1 else (fold + 2) * block
        train_end = test_start - embargo
        if train_end < min_train_bars or (test_end - test_start) < 30:
            continue
        splits.append((np.arange(0, train_end, dtype=np.int64), np.arange(test_start, test_end, dtype=np.int64)))
    return splits


# =====================================================================
# PILAR 1 — CALIBRACAO DE INCERTEZA (UncertaintyCalibrator)
# =====================================================================


def compute_calibration_metrics(
    y_true: np.ndarray,
    probs: np.ndarray,
    *,
    p_lcb: np.ndarray | None = None,
    p_ucb: np.ndarray | None = None,
    n_bins: int = 10,
) -> dict[str, Any]:
    """Calcula Brier, BSS, Log-Loss, ECE, MCE e cobertura empirica do intervalo 95%."""
    yv = np.asarray(y_true, dtype=float)
    pv = _clip_prob(probs)
    mask = np.isfinite(yv) & np.isfinite(pv) & ((yv == 0.0) | (yv == 1.0))
    n = int(np.sum(mask))
    if n == 0:
        return {
            "n": 0,
            "brier": None,
            "bss": None,
            "log_loss": None,
            "ece": None,
            "mce": None,
            "interval_95_coverage": None,
            "mean_interval_width": None,
        }

    ym = yv[mask]
    pm = pv[mask]
    brier = float(np.mean((pm - ym) ** 2))
    bss = compute_brier_skill_score(ym, pm)
    log_loss = float(-np.mean(ym * np.log(pm) + (1.0 - ym) * np.log(1.0 - pm)))

    edges = np.linspace(0.0, 1.0, int(n_bins) + 1)
    ece = 0.0
    mce = 0.0
    cov_num = 0.0
    cov_den = 0.0
    lcb_m = _clip_prob(p_lcb)[mask] if p_lcb is not None else None
    ucb_m = _clip_prob(p_ucb)[mask] if p_ucb is not None else None

    for b in range(int(n_bins)):
        lo, hi = edges[b], edges[b + 1]
        in_bin = (pm >= lo) & (pm <= hi if b == n_bins - 1 else pm < hi)
        cnt = int(np.sum(in_bin))
        if cnt == 0:
            continue
        emp = float(np.mean(ym[in_bin]))
        conf = float(np.mean(pm[in_bin]))
        gap = abs(emp - conf)
        ece += (cnt / n) * gap
        if gap > mce:
            mce = gap
        if lcb_m is not None and ucb_m is not None and cnt >= 10:
            lo_b = float(np.mean(lcb_m[in_bin]))
            hi_b = float(np.mean(ucb_m[in_bin]))
            if lo_b <= emp <= hi_b:
                cov_num += cnt
            cov_den += cnt

    interval_cov = float(cov_num / cov_den) if cov_den > 0 else None
    mean_width = float(np.mean(ucb_m - lcb_m)) if (lcb_m is not None and ucb_m is not None) else None

    return {
        "n": n,
        "brier": round(brier, 6),
        "bss": round(bss, 6),
        "log_loss": round(log_loss, 6),
        "ece": round(float(ece), 6),
        "mce": round(float(mce), 6),
        "interval_95_coverage": round(interval_cov, 6) if interval_cov is not None else None,
        "mean_interval_width": round(mean_width, 6) if mean_width is not None else None,
    }


class UncertaintyCalibrator:
    """Calibrador causal de probabilidade e incerteza (Platt, Temperature Scaling, Beta-Bin Shrinkage).

    Ajusta exclusivamente sobre dados de calibracao dentro do fold de treino, produzindo
    probabilidade calibrada e limites de incerteza (p_std, p_lcb_95, p_ucb_95) combinando
    variancia epistemica (sub-folds internos) e variancia amostral (posterior Beta/Wilson).
    """

    METHODS: tuple[str, ...] = ("platt", "temperature", "beta_bin_shrinkage")

    def __init__(
        self,
        *,
        n_bins: int = 10,
        laplace_strength: float = 20.0,
        z_value: float = 1.96,
    ) -> None:
        self.n_bins = max(3, int(n_bins))
        self.laplace_strength = max(1.0, float(laplace_strength))
        self.z_value = float(z_value)
        self._fitted: bool = False
        self._base_rate: float = 0.5
        self._platt_lr: LogisticRegression | None = None
        self._temperature: float = 1.0
        self._bin_edges: np.ndarray = np.array([0.0, 1.0], dtype=float)
        self._bin_alpha: np.ndarray = np.array([10.0], dtype=float)
        self._bin_beta: np.ndarray = np.array([10.0], dtype=float)
        self._selected_method: str = "beta_bin_shrinkage"
        self._epistemic_floor_std: float = 0.015

    @property
    def selected_method(self) -> str:
        return self._selected_method

    def _fit_parameters_only(self, p: np.ndarray, y: np.ndarray) -> None:
        self._base_rate = float(np.mean(y))
        logits = _logit(p)
        lr = LogisticRegression(max_iter=300, solver="lbfgs")
        lr.fit(logits.reshape(-1, 1), y.astype(int))
        self._platt_lr = lr

        temp_grid = np.geomspace(0.25, 12.0, 48)
        best_t = 1.0
        best_nll = float("inf")
        for t_cand in temp_grid:
            pt = _clip_prob(_sigmoid(logits / float(t_cand)))
            nll = float(-np.mean(y * np.log(pt) + (1.0 - y) * np.log(1.0 - pt)))
            if nll < best_nll:
                best_nll = nll
                best_t = float(t_cand)
        self._temperature = best_t

        q_edges = np.unique(np.quantile(p, np.linspace(0.0, 1.0, self.n_bins + 1)))
        if len(q_edges) < 2:
            q_edges = np.array([0.0, 1.0], dtype=float)
        else:
            q_edges[0] = 0.0
            q_edges[-1] = 1.0
        self._bin_edges = q_edges
        nb = len(q_edges) - 1
        a_arr = np.empty(nb, dtype=float)
        b_arr = np.empty(nb, dtype=float)
        prior_a = self.laplace_strength * self._base_rate
        prior_b = self.laplace_strength * (1.0 - self._base_rate)
        bin_idx = np.clip(np.searchsorted(q_edges[1:-1], p, side="right"), 0, nb - 1)
        for bi in range(nb):
            sel = bin_idx == bi
            k_pos = float(np.sum(y[sel]))
            k_tot = float(np.sum(sel))
            a_arr[bi] = prior_a + k_pos
            b_arr[bi] = prior_b + (k_tot - k_pos)
        self._bin_alpha = a_arr
        self._bin_beta = b_arr
        self._fitted = True

    def fit(
        self,
        raw_probs_cal: np.ndarray,
        y_cal: np.ndarray,
        *,
        epistemic_std_cal: np.ndarray | None = None,
    ) -> "UncertaintyCalibrator":
        p = _clip_prob(raw_probs_cal)
        y = np.asarray(y_cal, dtype=float)
        mask = np.isfinite(p) & np.isfinite(y) & ((y == 0.0) | (y == 1.0))
        p = p[mask]
        y = y[mask]

        if len(y) < 30 or len(np.unique(y)) < 2:
            self._base_rate = float(np.mean(y)) if len(y) > 0 else 0.5
            self._platt_lr = None
            self._temperature = 1.0
            self._bin_edges = np.array([0.0, 1.0], dtype=float)
            a0 = self.laplace_strength * self._base_rate
            b0 = self.laplace_strength * (1.0 - self._base_rate)
            self._bin_alpha = np.array([a0 + float(np.sum(y))], dtype=float)
            self._bin_beta = np.array([b0 + float(len(y) - np.sum(y))], dtype=float)
            self._selected_method = "beta_bin_shrinkage"
            self._epistemic_floor_std = 0.025
            self._fitted = True
            return self

        self._base_rate = float(np.mean(y))
        logits = _logit(p)

        # 1. Platt scaling (regularized logistic on logit)
        lr = LogisticRegression(max_iter=300, solver="lbfgs")
        lr.fit(logits.reshape(-1, 1), y.astype(int))
        self._platt_lr = lr

        # 2. Temperature scaling via deterministic grid search minimizing NLL
        temp_grid = np.geomspace(0.25, 12.0, 48)
        best_t = 1.0
        best_nll = float("inf")
        for t_cand in temp_grid:
            pt = _clip_prob(_sigmoid(logits / float(t_cand)))
            nll = float(-np.mean(y * np.log(pt) + (1.0 - y) * np.log(1.0 - pt)))
            if nll < best_nll:
                best_nll = nll
                best_t = float(t_cand)
        self._temperature = best_t

        # 3. Stratified Beta-Bin Shrinkage with Laplace smoothing
        q_edges = np.unique(np.quantile(p, np.linspace(0.0, 1.0, self.n_bins + 1)))
        if len(q_edges) < 2:
            q_edges = np.array([0.0, 1.0], dtype=float)
        else:
            q_edges[0] = 0.0
            q_edges[-1] = 1.0
        self._bin_edges = q_edges
        nb = len(q_edges) - 1
        a_arr = np.empty(nb, dtype=float)
        b_arr = np.empty(nb, dtype=float)
        prior_a = self.laplace_strength * self._base_rate
        prior_b = self.laplace_strength * (1.0 - self._base_rate)
        bin_idx = np.clip(np.searchsorted(q_edges[1:-1], p, side="right"), 0, nb - 1)
        for bi in range(nb):
            sel = bin_idx == bi
            k_pos = float(np.sum(y[sel]))
            k_tot = float(np.sum(sel))
            a_arr[bi] = prior_a + k_pos
            b_arr[bi] = prior_b + (k_tot - k_pos)
        self._bin_alpha = a_arr
        self._bin_beta = b_arr

        self._fitted = True
        # Select best calibrator strictly out-of-sample via chronological split inside calibration set
        split_at = max(25, int(len(y) * 0.6))
        if len(y) - split_at >= 20 and len(np.unique(y[:split_at])) >= 2:
            sub = UncertaintyCalibrator(
                n_bins=self.n_bins,
                laplace_strength=self.laplace_strength,
                z_value=self.z_value,
            )
            sub._fit_parameters_only(p[:split_at], y[:split_at])
            p_val = p[split_at:]
            y_val = y[split_at:]
            best_m = "beta_bin_shrinkage"
            best_brier = float("inf")
            for method in self.METHODS:
                pred_val = sub.predict_method(p_val, method=method)
                br = float(np.mean((pred_val - y_val) ** 2))
                if br < best_brier:
                    best_brier = br
                    best_m = method
            self._selected_method = best_m
        else:
            self._selected_method = "beta_bin_shrinkage"

        if epistemic_std_cal is not None and len(epistemic_std_cal) == len(mask):
            es = np.asarray(epistemic_std_cal, dtype=float)[mask]
            es = es[np.isfinite(es)]
            self._epistemic_floor_std = float(np.clip(np.median(es), 0.005, 0.10)) if len(es) else 0.015
        else:
            self._epistemic_floor_std = 0.015

        self._fitted = True
        return self

    def _beta_bin_params(self, raw_probs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        p = _clip_prob(raw_probs)
        nb = len(self._bin_alpha)
        if nb <= 1:
            idx = np.zeros(len(p), dtype=np.int64)
        else:
            idx = np.clip(np.searchsorted(self._bin_edges[1:-1], p, side="right"), 0, nb - 1)
        return self._bin_alpha[idx], self._bin_beta[idx]

    def predict_method(self, raw_probs: np.ndarray, *, method: str) -> np.ndarray:
        if not self._fitted:
            raise RuntimeError("UncertaintyCalibrator precisa de fit() antes de predict().")
        p = _clip_prob(raw_probs)
        if method == "raw":
            return p
        if method == "platt":
            if self._platt_lr is None:
                return np.full(len(p), self._base_rate, dtype=float)
            return _clip_prob(self._platt_lr.predict_proba(_logit(p).reshape(-1, 1))[:, 1])
        if method == "temperature":
            return _clip_prob(_sigmoid(_logit(p) / max(self._temperature, 1e-3)))
        if method == "beta_bin_shrinkage":
            a, b = self._beta_bin_params(p)
            return _clip_prob(a / (a + b))
        raise ValueError(f"Metodo de calibracao invalido: {method}")

    def predict_with_uncertainty(
        self,
        raw_probs: np.ndarray,
        *,
        epistemic_std: np.ndarray | None = None,
        method: str | None = None,
    ) -> dict[str, np.ndarray]:
        """Retorna p_cal, p_std, p_lcb_95 e p_ucb_95 estritamente em (0, 1) com p_lcb <= p_cal <= p_ucb."""
        chosen = method or self._selected_method
        p_cal = self.predict_method(raw_probs, method=chosen)
        a, b = self._beta_bin_params(raw_probs)
        ab = a + b
        sample_var = (a * b) / (ab * ab * (ab + 1.0))

        if epistemic_std is not None:
            ep = np.asarray(epistemic_std, dtype=float)
            ep = np.where(np.isfinite(ep), np.maximum(ep, self._epistemic_floor_std), self._epistemic_floor_std)
        else:
            ep = np.full(len(p_cal), self._epistemic_floor_std, dtype=float)

        p_std = np.sqrt(sample_var + ep * ep)
        margin = self.z_value * p_std
        p_lcb = np.clip(p_cal - margin, 1e-6, p_cal)
        p_ucb = np.clip(p_cal + margin, p_cal, 1.0 - 1e-6)
        return {
            "p_cal": p_cal,
            "p_std": p_std,
            "p_lcb_95": p_lcb,
            "p_ucb_95": p_ucb,
        }


# =====================================================================
# PILAR 2 — DETECCAO CAUSAL DE REGIMES DE LOSS (CausalLossRegimeDetector)
# =====================================================================


@dataclass(frozen=True)
class LossRegimeConfig:
    warmup_bars: int = 60
    horizon: int = 1
    baseline_loss_rate: float = 0.50
    ewma_alpha: float = 0.08
    ewma_adverse_threshold: float = 0.58
    ewma_favorable_max: float = 0.49
    cusum_drift: float = 0.03
    cusum_adverse_threshold: float = 2.50
    cusum_favorable_max: float = 0.80
    max_loss_streak: int = 5
    vol_short_window: int = 10
    vol_long_window: int = 60
    whipsaw_window: int = 20
    vol_shock_z: float = 2.25
    compression_shock_z: float = 2.25
    whipsaw_shock_z: float = 2.00
    instability_favorable_max: float = 1.25


class CausalLossRegimeDetector:
    """Detector online 100% causal de regimes de LOSS.

    No instante t, usa EXCLUSIVAMENTE:
    - candles OHLC ate t (inclusive),
    - resultados liquidados ate t - horizon (inclusive; nunca t nem futuro).
    """

    def __init__(self, config: LossRegimeConfig | None = None) -> None:
        self.config = config or LossRegimeConfig()

    def evaluate_series(
        self,
        open_arr: np.ndarray,
        high_arr: np.ndarray,
        low_arr: np.ndarray,
        close_arr: np.ndarray,
        resolved_losses: np.ndarray | None = None,
    ) -> dict[str, Any]:
        """Avalia regime causal barra a barra.

        Args:
            resolved_losses: vetor de tamanho n onde resolved_losses[i] = 1.0 se o sinal emitido
                na barra i resultou em LOSS, 0.0 se WIN, NaN se empate/sem sinal.
                No instante t, apenas resolved_losses[t - horizon] e incorporado ao estado.
        """
        cfg = self.config
        o = np.asarray(open_arr, dtype=float)
        h = np.asarray(high_arr, dtype=float)
        l = np.asarray(low_arr, dtype=float)
        c = np.asarray(close_arr, dtype=float)
        n = len(c)

        losses_in = (
            np.asarray(resolved_losses, dtype=float)
            if resolved_losses is not None
            else np.full(n, np.nan, dtype=float)
        )

        ewma_loss = np.full(n, cfg.baseline_loss_rate, dtype=float)
        cusum_loss = np.zeros(n, dtype=float)
        loss_streak = np.zeros(n, dtype=np.int64)
        vol_z = np.zeros(n, dtype=float)
        compression_z = np.zeros(n, dtype=float)
        whipsaw_z = np.zeros(n, dtype=float)
        instability_score = np.zeros(n, dtype=float)
        regimes: list[str] = [REGIME_ADVERSE] * n
        reasons_all: list[list[str]] = [[] for _ in range(n)]

        if n == 0:
            return {
                "ewma_loss_rate": ewma_loss,
                "cusum_loss": cusum_loss,
                "loss_streak": loss_streak,
                "vol_z": vol_z,
                "compression_z": compression_z,
                "whipsaw_z": whipsaw_z,
                "instability_score": instability_score,
                "regimes": regimes,
                "reasons": reasons_all,
            }

        safe_c = np.where(c > 0.0, c, np.nan)
        log_c = np.log(safe_c)
        ret_1 = np.zeros(n, dtype=float)
        if n > 1:
            ret_1[1:] = np.nan_to_num(log_c[1:] - log_c[:-1], nan=0.0, posinf=0.0, neginf=0.0)
        rel_range = np.nan_to_num(np.maximum(h - l, 0.0) / np.maximum(np.abs(c), 1e-12), nan=0.0)
        sign_r = np.sign(ret_1)
        flip = np.zeros(n, dtype=float)
        if n > 2:
            flip[2:] = ((sign_r[2:] * sign_r[1:-1]) < 0.0).astype(float)

        vol_short = np.zeros(n, dtype=float)
        ws = max(2, int(cfg.vol_short_window))
        wl = max(ws + 5, int(cfg.vol_long_window))
        ww = max(5, int(cfg.whipsaw_window))

        cur_ewma = float(cfg.baseline_loss_rate)
        cur_cusum = 0.0
        cur_streak = 0
        hz = max(1, int(cfg.horizon))

        cs_ret = np.concatenate(([0.0], np.cumsum(ret_1)))
        cs_ret2 = np.concatenate(([0.0], np.cumsum(ret_1 * ret_1)))
        cs_rng = np.concatenate(([0.0], np.cumsum(rel_range)))
        cs_rng2 = np.concatenate(([0.0], np.cumsum(rel_range * rel_range)))
        cs_flip = np.concatenate(([0.0], np.cumsum(flip)))

        for t in range(n):
            res_idx = t - hz
            if res_idx >= 0 and res_idx < len(losses_in):
                val = float(losses_in[res_idx])
                if math.isfinite(val) and (val == 0.0 or val == 1.0):
                    cur_ewma = cfg.ewma_alpha * val + (1.0 - cfg.ewma_alpha) * cur_ewma
                    cur_cusum = max(0.0, cur_cusum + (val - (cfg.baseline_loss_rate + cfg.cusum_drift)))
                    cur_streak = (cur_streak + 1) if val == 1.0 else 0

            ewma_loss[t] = cur_ewma
            cusum_loss[t] = cur_cusum
            loss_streak[t] = cur_streak

            s0 = max(0, t - ws + 1)
            cnt_s = t - s0 + 1
            mean_r = (cs_ret[t + 1] - cs_ret[s0]) / cnt_s
            var_r = max(0.0, (cs_ret2[t + 1] - cs_ret2[s0]) / cnt_s - mean_r * mean_r)
            vol_short[t] = math.sqrt(var_r)

            if t >= wl:
                l0 = t - wl + 1
                v_win = vol_short[l0 : t + 1]
                v_mu = float(np.mean(v_win))
                v_sd = float(np.std(v_win))
                vol_z[t] = (vol_short[t] - v_mu) / max(v_sd, 1e-12) if v_sd > 1e-12 else 0.0

                cnt_l = t - l0 + 1
                r_mu = (cs_rng[t + 1] - cs_rng[l0]) / cnt_l
                r_var = max(0.0, (cs_rng2[t + 1] - cs_rng2[l0]) / cnt_l - r_mu * r_mu)
                r_sd = math.sqrt(r_var)
                rs_mu = (cs_rng[t + 1] - cs_rng[s0]) / cnt_s
                compression_z[t] = (rs_mu - r_mu) / max(r_sd, 1e-12) if r_sd > 1e-12 else 0.0

                w0 = max(0, t - ww + 1)
                cnt_w = t - w0 + 1
                flip_rate = (cs_flip[t + 1] - cs_flip[w0]) / cnt_w
                whipsaw_z[t] = (flip_rate - 0.5) / max(0.5 / math.sqrt(cnt_w), 1e-12)

            inst = max(0.0, float(vol_z[t])) + max(0.0, float(-compression_z[t])) + max(0.0, float(whipsaw_z[t]))
            instability_score[t] = inst

            bar_reasons: list[str] = []
            if t < cfg.warmup_bars:
                bar_reasons.append("INSUFFICIENT_WARMUP")
                regimes[t] = REGIME_ADVERSE
            else:
                if cur_cusum >= cfg.cusum_adverse_threshold:
                    bar_reasons.append("CUSUM_LOSS_SHIFT")
                if cur_ewma >= cfg.ewma_adverse_threshold:
                    bar_reasons.append("EWMA_LOSS_EXCESS")
                if cur_streak >= cfg.max_loss_streak:
                    bar_reasons.append("LOSS_STREAK_BREACH")
                if vol_z[t] >= cfg.vol_shock_z:
                    bar_reasons.append("VOLATILITY_SHOCK")
                if compression_z[t] <= -cfg.compression_shock_z:
                    bar_reasons.append("RANGE_COMPRESSION_SHOCK")
                if whipsaw_z[t] >= cfg.whipsaw_shock_z:
                    bar_reasons.append("WHIPSAW_CHOP_SHOCK")

                if bar_reasons:
                    regimes[t] = REGIME_ADVERSE
                elif (
                    cur_cusum <= cfg.cusum_favorable_max
                    and cur_ewma <= cfg.ewma_favorable_max
                    and inst <= cfg.instability_favorable_max
                ):
                    regimes[t] = REGIME_FAVORABLE
                else:
                    regimes[t] = REGIME_NEUTRAL

            reasons_all[t] = bar_reasons

        return {
            "ewma_loss_rate": ewma_loss,
            "cusum_loss": cusum_loss,
            "loss_streak": loss_streak,
            "vol_z": vol_z,
            "compression_z": compression_z,
            "whipsaw_z": whipsaw_z,
            "instability_score": instability_score,
            "regimes": regimes,
            "reasons": reasons_all,
        }


def verify_loss_regime_anti_leakage(
    open_arr: np.ndarray,
    high_arr: np.ndarray,
    low_arr: np.ndarray,
    close_arr: np.ndarray,
    resolved_losses: np.ndarray,
    *,
    config: LossRegimeConfig | None = None,
    seed: int = 2026,
) -> dict[str, Any]:
    """Perturba barras > t_cut e resultados > t_cut - horizon; exige max_diff == 0.0 ate t_cut."""
    detector = CausalLossRegimeDetector(config=config)
    hz = detector.config.horizon
    base = detector.evaluate_series(open_arr, high_arr, low_arr, close_arr, resolved_losses)
    n = len(close_arr)
    if n < 120:
        return {"passed": False, "max_diff": float("inf"), "regime_mismatches": n, "cutoffs_tested": []}

    rng = np.random.default_rng(int(seed))
    cutoffs = [int(n * 0.25), int(n * 0.50), int(n * 0.75)]
    max_diff = 0.0
    mismatches = 0

    numeric_keys = (
        "ewma_loss_rate",
        "cusum_loss",
        "loss_streak",
        "vol_z",
        "compression_z",
        "whipsaw_z",
        "instability_score",
    )

    for t_cut in cutoffs:
        o_p = np.asarray(open_arr, dtype=float).copy()
        h_p = np.asarray(high_arr, dtype=float).copy()
        l_p = np.asarray(low_arr, dtype=float).copy()
        c_p = np.asarray(close_arr, dtype=float).copy()
        loss_p = np.asarray(resolved_losses, dtype=float).copy()

        mult = rng.uniform(0.5, 2.5, size=n - (t_cut + 1))
        o_p[t_cut + 1 :] *= mult
        h_p[t_cut + 1 :] *= mult * 1.15
        l_p[t_cut + 1 :] *= mult * 0.85
        c_p[t_cut + 1 :] *= mult

        future_loss_start = max(0, t_cut - hz + 1)
        loss_p[future_loss_start:] = np.where(
            np.isfinite(loss_p[future_loss_start:]),
            1.0 - loss_p[future_loss_start:],
            1.0,
        )

        pert = detector.evaluate_series(o_p, h_p, l_p, c_p, loss_p)
        for key in numeric_keys:
            diff = float(np.max(np.abs(np.asarray(base[key][: t_cut + 1], dtype=float) - np.asarray(pert[key][: t_cut + 1], dtype=float))))
            if diff > max_diff:
                max_diff = diff
        for i in range(t_cut + 1):
            if base["regimes"][i] != pert["regimes"][i]:
                mismatches += 1

    return {
        "passed": bool(max_diff == 0.0 and mismatches == 0),
        "max_diff": float(max_diff),
        "regime_mismatches": int(mismatches),
        "cutoffs_tested": cutoffs,
    }


# =====================================================================
# PILAR 3 — ABSTENCAO SELETIVA ANTI-LOSS (SelectiveAbstentionGate)
# =====================================================================


@dataclass(frozen=True)
class AbstentionPolicy:
    name: str
    block_adverse_regime: bool = True
    require_favorable_only: bool = False
    min_p_lcb: float = 0.50
    max_p_std: float = 0.12
    min_warmup_bars: int = 60


PRE_REGISTERED_ABSTENTION_GRID: tuple[AbstentionPolicy, ...] = (
    AbstentionPolicy(name="BASELINE_ALL", block_adverse_regime=False, require_favorable_only=False, min_p_lcb=0.0, max_p_std=1.0, min_warmup_bars=0),
    AbstentionPolicy(name="REGIME_ONLY", block_adverse_regime=True, require_favorable_only=False, min_p_lcb=0.0, max_p_std=1.0, min_warmup_bars=60),
    AbstentionPolicy(name="LCB_0.50", block_adverse_regime=True, require_favorable_only=False, min_p_lcb=0.50, max_p_std=0.10, min_warmup_bars=60),
    AbstentionPolicy(name="LCB_0.51", block_adverse_regime=True, require_favorable_only=False, min_p_lcb=0.51, max_p_std=0.10, min_warmup_bars=60),
    AbstentionPolicy(name="LCB_0.52", block_adverse_regime=True, require_favorable_only=False, min_p_lcb=0.52, max_p_std=0.10, min_warmup_bars=60),
    AbstentionPolicy(name="LCB_0.53", block_adverse_regime=True, require_favorable_only=False, min_p_lcb=0.53, max_p_std=0.10, min_warmup_bars=60),
    AbstentionPolicy(name="FAVORABLE_ONLY_LCB_0.50", block_adverse_regime=True, require_favorable_only=True, min_p_lcb=0.50, max_p_std=0.10, min_warmup_bars=60),
    AbstentionPolicy(name="STRICT_BREAKEVEN_LCB_0.5556", block_adverse_regime=True, require_favorable_only=False, min_p_lcb=BREAKEVEN_WIN_RATE_80, max_p_std=0.10, min_warmup_bars=60),
)


class SelectiveAbstentionGate:
    """Gate fail-closed de abstencao seletiva combinando calibracao, incerteza e regime de LOSS."""

    REAL_ORDERS: int = 0
    LIVE_EXECUTION: str = "DISABLED"

    def __init__(self, policy: AbstentionPolicy) -> None:
        self.policy = policy

    def decide_single(
        self,
        *,
        p_up_cal: float,
        p_up_lcb_95: float,
        p_up_ucb_95: float,
        p_std: float,
        regime: str,
        bar_index: int,
    ) -> dict[str, Any]:
        reasons: list[str] = []
        vals = (p_up_cal, p_up_lcb_95, p_up_ucb_95, p_std)
        if any(not math.isfinite(float(v)) for v in vals) or not (0.0 < p_up_cal < 1.0):
            return {
                "decision": DECISION_ABSTAIN,
                "abstain": True,
                "direction": "AGUARDAR",
                "reasons": ["INVALID_INPUT"],
                "real_orders": self.REAL_ORDERS,
                "live_execution": self.LIVE_EXECUTION,
            }

        is_up = p_up_cal >= 0.5
        p_dir_cal = p_up_cal if is_up else (1.0 - p_up_cal)
        p_dir_lcb = p_up_lcb_95 if is_up else (1.0 - p_up_ucb_95)

        if bar_index < self.policy.min_warmup_bars:
            reasons.append("INSUFFICIENT_WARMUP")
        if self.policy.block_adverse_regime and regime == REGIME_ADVERSE:
            reasons.append("ADVERSE_LOSS_REGIME")
        if self.policy.require_favorable_only and regime != REGIME_FAVORABLE:
            reasons.append("REGIME_NOT_FAVORABLE")
        if p_dir_lcb < self.policy.min_p_lcb:
            reasons.append("CALIBRATED_LCB_BELOW_THRESHOLD")
        if p_std > self.policy.max_p_std:
            reasons.append("HIGH_EPISTEMIC_UNCERTAINTY")

        abstain = len(reasons) > 0
        return {
            "decision": DECISION_ABSTAIN if abstain else DECISION_CANDIDATE,
            "abstain": abstain,
            "direction": "AGUARDAR" if abstain else ("UP" if is_up else "DOWN"),
            "p_dir_cal": round(float(p_dir_cal), 6),
            "p_dir_lcb_95": round(float(p_dir_lcb), 6),
            "reasons": reasons,
            "real_orders": self.REAL_ORDERS,
            "live_execution": self.LIVE_EXECUTION,
        }

    def select_mask(
        self,
        *,
        p_up_cal: np.ndarray,
        p_up_lcb_95: np.ndarray,
        p_up_ucb_95: np.ndarray,
        p_std: np.ndarray,
        regimes: Sequence[str],
        bar_indices: np.ndarray,
    ) -> np.ndarray:
        is_up = p_up_cal >= 0.5
        p_dir_lcb = np.where(is_up, p_up_lcb_95, 1.0 - p_up_ucb_95)
        reg_arr = np.asarray(regimes, dtype=object)

        mask = (
            np.isfinite(p_up_cal)
            & np.isfinite(p_up_lcb_95)
            & np.isfinite(p_up_ucb_95)
            & np.isfinite(p_std)
            & (bar_indices >= self.policy.min_warmup_bars)
            & (p_dir_lcb >= self.policy.min_p_lcb)
            & (p_std <= self.policy.max_p_std)
        )
        if self.policy.block_adverse_regime:
            mask &= reg_arr != REGIME_ADVERSE
        if self.policy.require_favorable_only:
            mask &= reg_arr == REGIME_FAVORABLE
        return mask


# =====================================================================
# AVALIACAO COMPLETA POR ATIVO E TIMEFRAME (PURGED WALK-FORWARD)
# =====================================================================


def _fit_base_with_epistemic_std(
    X_train: np.ndarray,
    y_train: np.ndarray,
    X_eval: np.ndarray,
    *,
    n_subsplits: int = 3,
) -> tuple[np.ndarray, np.ndarray]:
    """Ajusta modelo linear minimalista (padrao MINIMAL_FROZEN_BASELINE) e estima desvio epistemico via sub-splits cronologicos."""
    scaler = StandardScaler()
    Xt = scaler.fit_transform(X_train)
    Xe = scaler.transform(X_eval)
    clf = LogisticRegression(max_iter=300, solver="lbfgs")
    clf.fit(Xt, y_train.astype(int))
    p_eval = _clip_prob(clf.predict_proba(Xe)[:, 1])

    n_tr = len(y_train)
    sub_preds: list[np.ndarray] = []
    chunk = n_tr // n_subsplits
    if chunk >= 40:
        for s in range(n_subsplits):
            start = s * (chunk // 2)
            end = min(n_tr, start + int(chunk * 1.5))
            ys = y_train[start:end]
            if len(ys) < 40 or len(np.unique(ys)) < 2:
                continue
            sc_s = StandardScaler()
            Xts = sc_s.fit_transform(X_train[start:end])
            Xes = sc_s.transform(X_eval)
            clf_s = LogisticRegression(max_iter=200, solver="lbfgs")
            clf_s.fit(Xts, ys.astype(int))
            sub_preds.append(_clip_prob(clf_s.predict_proba(Xes)[:, 1]))

    if len(sub_preds) >= 2:
        ep_std = np.std(np.vstack(sub_preds), axis=0, ddof=1)
    else:
        ep_std = np.full(len(X_eval), 0.015, dtype=float)
    return p_eval, ep_std


def evaluate_asset_timeframe(
    asset: str,
    timeframe: str,
    ohlcv: Mapping[str, np.ndarray],
    *,
    n_folds: int = 4,
    embargo_bars: int = 5,
    payout: float = DEFAULT_PAYOUT,
    n_boot: int = 400,
    seed: int = 101,
    policies: Sequence[AbstentionPolicy] = PRE_REGISTERED_ABSTENTION_GRID,
) -> dict[str, Any]:
    """Executa os 3 pilares da Frente B para um ativo e timeframe via Purged Walk-Forward."""
    o = np.asarray(ohlcv["o"], dtype=float)
    h = np.asarray(ohlcv["h"], dtype=float)
    l = np.asarray(ohlcv["l"], dtype=float)
    c = np.asarray(ohlcv["c"], dtype=float)
    n = len(c)

    feats = extract_minimal_causal_features(o, h, l, c)
    y_up = build_directional_targets(c, horizon=1)
    n_ties = int(np.sum(~np.isfinite(y_up[:-1]))) if n > 1 else 0

    splits = purged_walk_forward_splits(n, n_folds=n_folds, embargo_bars=embargo_bars)
    if not splits:
        return {
            "asset": asset,
            "timeframe": timeframe,
            "n_bars": n,
            "n_oos": 0,
            "status": "INSUFFICIENT_BARS",
        }

    oos_indices_list: list[np.ndarray] = []
    oos_y_list: list[np.ndarray] = []
    oos_raw_list: list[np.ndarray] = []
    oos_platt_list: list[np.ndarray] = []
    oos_temp_list: list[np.ndarray] = []
    oos_beta_list: list[np.ndarray] = []
    oos_sel_cal_list: list[np.ndarray] = []
    oos_lcb_list: list[np.ndarray] = []
    oos_ucb_list: list[np.ndarray] = []
    oos_std_list: list[np.ndarray] = []
    selected_methods: list[str] = []

    causal_resolved_losses = np.full(n, np.nan, dtype=float)

    for tr_idx, te_idx in splits:
        tr_valid = tr_idx[np.isfinite(y_up[tr_idx])]
        te_valid = te_idx[np.isfinite(y_up[te_idx])]
        if len(tr_valid) < 120 or len(te_valid) < 20:
            continue

        cal_cut = int(len(tr_valid) * 0.70)
        base_idx = tr_valid[:cal_cut]
        cal_idx = tr_valid[cal_cut:]
        if len(base_idx) < 60 or len(cal_idx) < 30:
            continue
        if len(np.unique(y_up[base_idx])) < 2 or len(np.unique(y_up[cal_idx])) < 2:
            continue

        p_cal_raw, ep_cal = _fit_base_with_epistemic_std(feats[base_idx], y_up[base_idx], feats[cal_idx])
        calibrator = UncertaintyCalibrator(n_bins=10, laplace_strength=20.0)
        calibrator.fit(p_cal_raw, y_up[cal_idx], epistemic_std_cal=ep_cal)
        selected_methods.append(calibrator.selected_method)

        p_te_raw, ep_te = _fit_base_with_epistemic_std(feats[base_idx], y_up[base_idx], feats[te_valid])
        p_te_platt = calibrator.predict_method(p_te_raw, method="platt")
        p_te_temp = calibrator.predict_method(p_te_raw, method="temperature")
        p_te_beta = calibrator.predict_method(p_te_raw, method="beta_bin_shrinkage")
        unc = calibrator.predict_with_uncertainty(p_te_raw, epistemic_std=ep_te)

        pred_up = unc["p_cal"] >= 0.5
        actual_up = y_up[te_valid] > 0.5
        causal_resolved_losses[te_valid] = (pred_up != actual_up).astype(float)

        oos_indices_list.append(te_valid)
        oos_y_list.append(y_up[te_valid])
        oos_raw_list.append(p_te_raw)
        oos_platt_list.append(p_te_platt)
        oos_temp_list.append(p_te_temp)
        oos_beta_list.append(p_te_beta)
        oos_sel_cal_list.append(unc["p_cal"])
        oos_lcb_list.append(unc["p_lcb_95"])
        oos_ucb_list.append(unc["p_ucb_95"])
        oos_std_list.append(unc["p_std"])

    if not oos_indices_list:
        return {
            "asset": asset,
            "timeframe": timeframe,
            "n_bars": n,
            "n_oos": 0,
            "status": "NO_VALID_FOLDS",
        }

    oos_idx = np.concatenate(oos_indices_list)
    oos_y = np.concatenate(oos_y_list)
    oos_raw = np.concatenate(oos_raw_list)
    oos_platt = np.concatenate(oos_platt_list)
    oos_temp = np.concatenate(oos_temp_list)
    oos_beta = np.concatenate(oos_beta_list)
    oos_cal = np.concatenate(oos_sel_cal_list)
    oos_lcb = np.concatenate(oos_lcb_list)
    oos_ucb = np.concatenate(oos_ucb_list)
    oos_std = np.concatenate(oos_std_list)

    calibration_report = {
        "raw": compute_calibration_metrics(oos_y, oos_raw),
        "platt": compute_calibration_metrics(oos_y, oos_platt),
        "temperature": compute_calibration_metrics(oos_y, oos_temp),
        "beta_bin_shrinkage": compute_calibration_metrics(oos_y, oos_beta),
        "selected_causal": compute_calibration_metrics(oos_y, oos_cal, p_lcb=oos_lcb, p_ucb=oos_ucb),
        "fold_selected_methods": selected_methods,
    }

    detector = CausalLossRegimeDetector()
    regime_out = detector.evaluate_series(o, h, l, c, causal_resolved_losses)
    anti_leakage = verify_loss_regime_anti_leakage(o, h, l, c, causal_resolved_losses, seed=seed)

    oos_regimes = [regime_out["regimes"][int(i)] for i in oos_idx]
    oos_hits = ((oos_cal >= 0.5) == (oos_y > 0.5)).astype(float)
    oos_losses = 1.0 - oos_hits

    regime_stats: dict[str, Any] = {}
    for label in (REGIME_FAVORABLE, REGIME_NEUTRAL, REGIME_ADVERSE):
        rmask = np.asarray([r == label for r in oos_regimes], dtype=bool)
        cnt = int(np.sum(rmask))
        regime_stats[label] = {
            "n": cnt,
            "share": round(cnt / len(oos_idx), 6),
            "loss_rate": round(float(np.mean(oos_losses[rmask])), 6) if cnt > 0 else None,
            "win_rate": round(float(np.mean(oos_hits[rmask])), 6) if cnt > 0 else None,
        }

    baseline_loss_rate = float(np.mean(oos_losses))
    policy_results: list[dict[str, Any]] = []
    for p_i, policy in enumerate(policies):
        gate = SelectiveAbstentionGate(policy)
        sel = gate.select_mask(
            p_up_cal=oos_cal,
            p_up_lcb_95=oos_lcb,
            p_up_ucb_95=oos_ucb,
            p_std=oos_std,
            regimes=oos_regimes,
            bar_indices=oos_idx,
        )
        n_sel = int(np.sum(sel))
        cov = float(n_sel / len(oos_idx))
        collapsed = bool(cov < MIN_OPERATIONAL_COVERAGE or n_sel < MIN_OPERATIONAL_SAMPLES)
        if n_sel > 0:
            mbb = moving_block_bootstrap_ev_lcb(
                oos_hits[sel],
                payout=payout,
                block_size=20,
                n_boot=n_boot,
                alpha=0.05,
                seed=seed + p_i * 17,
            )
            lr_sel = 1.0 - float(mbb["win_rate"])
            lr_red_pp = (baseline_loss_rate - lr_sel) * 100.0
        else:
            mbb = {"n": 0, "win_rate": None, "ev": None, "ev_lcb": None, "ev_ucb": None, "se_ev": None, "p_value": 1.0}
            lr_sel = None
            lr_red_pp = None

        policy_results.append(
            {
                "policy": policy.name,
                "n_selected": n_sel,
                "coverage": round(cov, 6),
                "coverage_collapsed": collapsed,
                "win_rate": mbb["win_rate"],
                "loss_rate": round(lr_sel, 6) if lr_sel is not None else None,
                "loss_rate_reduction_pp": round(lr_red_pp, 4) if lr_red_pp is not None else None,
                "ev80": mbb["ev"],
                "ev_lcb_95": mbb["ev_lcb"],
                "ev_ucb_95": mbb["ev_ucb"],
                "p_value": 1.0 if collapsed else mbb["p_value"],
            }
        )

    return {
        "asset": asset,
        "timeframe": timeframe,
        "experimental_profile": EXPERIMENTAL_PROFILE_MINIMAL_FROZEN,
        "n_bars": n,
        "n_ties_excluded": n_ties,
        "n_oos": int(len(oos_idx)),
        "calibration": calibration_report,
        "loss_regime": {
            "anti_leakage": anti_leakage,
            "oos_regime_stats": regime_stats,
        },
        "abstention_policies": policy_results,
        "_oos_arrays": {
            "y": oos_y,
            "raw": oos_raw,
            "platt": oos_platt,
            "temperature": oos_temp,
            "beta_bin_shrinkage": oos_beta,
            "cal": oos_cal,
            "lcb": oos_lcb,
            "ucb": oos_ucb,
            "std": oos_std,
            "hits": oos_hits,
            "regimes": oos_regimes,
            "bar_indices": oos_idx,
        },
    }


def run_front_b_full_validation(
    m1_dir: str | Path = "/workspace/titan-archive/m1",
    *,
    timeframes: Sequence[str] = SUPPORTED_TIMEFRAMES,
    payout: float = DEFAULT_PAYOUT,
    n_folds: int = 4,
    embargo_bars: int = 5,
    n_boot: int = 400,
    seed: int = 101,
) -> dict[str, Any]:
    """Executa validacao completa da Frente B em todos os ativos OTC e timeframes (M1, M5, M15)."""
    csv_paths = sorted(Path(m1_dir).glob("*.csv"))
    if not csv_paths:
        raise FileNotFoundError(f"Nenhum CSV M1 encontrado em {m1_dir}")

    timeframe_reports: dict[str, Any] = {}
    all_hypotheses: list[dict[str, Any]] = []

    for tf_i, tf in enumerate(timeframes):
        per_asset: list[dict[str, Any]] = []
        pooled_y: list[np.ndarray] = []
        pooled_raw: list[np.ndarray] = []
        pooled_platt: list[np.ndarray] = []
        pooled_temp: list[np.ndarray] = []
        pooled_beta: list[np.ndarray] = []
        pooled_cal: list[np.ndarray] = []
        pooled_lcb: list[np.ndarray] = []
        pooled_ucb: list[np.ndarray] = []
        pooled_std: list[np.ndarray] = []
        pooled_hits: list[np.ndarray] = []
        pooled_regimes: list[str] = []
        pooled_bar_idx: list[np.ndarray] = []

        tf_anti_leak_max_diff = 0.0
        tf_anti_leak_all_passed = True

        for a_i, path in enumerate(csv_paths):
            asset = path.stem
            m1_data = load_dev_m1_csv(path)
            tf_data = aggregate_m1_to_timeframe(m1_data, tf)
            res = evaluate_asset_timeframe(
                asset,
                tf,
                tf_data,
                n_folds=n_folds,
                embargo_bars=embargo_bars,
                payout=payout,
                n_boot=n_boot,
                seed=seed + tf_i * 1000 + a_i * 31,
            )
            arrs = res.pop("_oos_arrays", None)
            per_asset.append(res)

            if arrs is not None:
                pooled_y.append(arrs["y"])
                pooled_raw.append(arrs["raw"])
                pooled_platt.append(arrs["platt"])
                pooled_temp.append(arrs["temperature"])
                pooled_beta.append(arrs["beta_bin_shrinkage"])
                pooled_cal.append(arrs["cal"])
                pooled_lcb.append(arrs["lcb"])
                pooled_ucb.append(arrs["ucb"])
                pooled_std.append(arrs["std"])
                pooled_hits.append(arrs["hits"])
                pooled_regimes.extend(arrs["regimes"])
                pooled_bar_idx.append(arrs["bar_indices"])

                al = res["loss_regime"]["anti_leakage"]
                tf_anti_leak_max_diff = max(tf_anti_leak_max_diff, float(al["max_diff"]))
                tf_anti_leak_all_passed = tf_anti_leak_all_passed and bool(al["passed"])

                for pol in res["abstention_policies"]:
                    if pol["policy"] != "BASELINE_ALL":
                        all_hypotheses.append(
                            {
                                "scope": "ASSET_POLICY",
                                "timeframe": tf,
                                "asset": asset,
                                "policy": pol["policy"],
                                "n_selected": pol["n_selected"],
                                "coverage": pol["coverage"],
                                "coverage_collapsed": pol["coverage_collapsed"],
                                "win_rate": pol["win_rate"],
                                "ev80": pol["ev80"],
                                "ev_lcb_95": pol["ev_lcb_95"],
                                "p_value": pol["p_value"],
                            }
                        )

        py = np.concatenate(pooled_y)
        praw = np.concatenate(pooled_raw)
        pplatt = np.concatenate(pooled_platt)
        ptemp = np.concatenate(pooled_temp)
        pbeta = np.concatenate(pooled_beta)
        pcal = np.concatenate(pooled_cal)
        plcb = np.concatenate(pooled_lcb)
        pucb = np.concatenate(pooled_ucb)
        pstd = np.concatenate(pooled_std)
        phits = np.concatenate(pooled_hits)
        plosses = 1.0 - phits
        pbar = np.concatenate(pooled_bar_idx)

        pooled_calibration = {
            "raw": compute_calibration_metrics(py, praw),
            "platt": compute_calibration_metrics(py, pplatt),
            "temperature": compute_calibration_metrics(py, ptemp),
            "beta_bin_shrinkage": compute_calibration_metrics(py, pbeta),
            "selected_causal": compute_calibration_metrics(py, pcal, p_lcb=plcb, p_ucb=pucb),
        }

        pooled_regime_stats: dict[str, Any] = {}
        for label in (REGIME_FAVORABLE, REGIME_NEUTRAL, REGIME_ADVERSE):
            rm = np.asarray([r == label for r in pooled_regimes], dtype=bool)
            cnt = int(np.sum(rm))
            pooled_regime_stats[label] = {
                "n": cnt,
                "share": round(cnt / len(py), 6),
                "loss_rate": round(float(np.mean(plosses[rm])), 6) if cnt > 0 else None,
                "win_rate": round(float(np.mean(phits[rm])), 6) if cnt > 0 else None,
            }

        adv_lr = pooled_regime_stats[REGIME_ADVERSE]["loss_rate"]
        non_adv_mask = np.asarray([r != REGIME_ADVERSE for r in pooled_regimes], dtype=bool)
        non_adv_lr = float(np.mean(plosses[non_adv_mask])) if np.any(non_adv_mask) else None
        loss_delta_adverse_vs_non_adverse_pp = (
            round((adv_lr - non_adv_lr) * 100.0, 4)
            if (adv_lr is not None and non_adv_lr is not None)
            else None
        )

        base_lr = float(np.mean(plosses))
        pooled_policies: list[dict[str, Any]] = []
        for p_i, policy in enumerate(PRE_REGISTERED_ABSTENTION_GRID):
            gate = SelectiveAbstentionGate(policy)
            sel = gate.select_mask(
                p_up_cal=pcal,
                p_up_lcb_95=plcb,
                p_up_ucb_95=pucb,
                p_std=pstd,
                regimes=pooled_regimes,
                bar_indices=pbar,
            )
            n_sel = int(np.sum(sel))
            cov = float(n_sel / len(py))
            collapsed = bool(cov < MIN_OPERATIONAL_COVERAGE or n_sel < MIN_OPERATIONAL_SAMPLES)
            if n_sel > 0:
                mbb = moving_block_bootstrap_ev_lcb(
                    phits[sel],
                    payout=payout,
                    block_size=20,
                    n_boot=n_boot,
                    alpha=0.05,
                    seed=seed + tf_i * 500 + p_i * 13,
                )
                lr_sel = 1.0 - float(mbb["win_rate"])
                lr_red_pp = (base_lr - lr_sel) * 100.0
            else:
                mbb = {"n": 0, "win_rate": None, "ev": None, "ev_lcb": None, "ev_ucb": None, "se_ev": None, "p_value": 1.0}
                lr_sel = None
                lr_red_pp = None

            row = {
                "policy": policy.name,
                "n_selected": n_sel,
                "coverage": round(cov, 6),
                "coverage_collapsed": collapsed,
                "win_rate": mbb["win_rate"],
                "loss_rate": round(lr_sel, 6) if lr_sel is not None else None,
                "loss_rate_reduction_pp": round(lr_red_pp, 4) if lr_red_pp is not None else None,
                "ev80": mbb["ev"],
                "ev_lcb_95": mbb["ev_lcb"],
                "ev_ucb_95": mbb["ev_ucb"],
                "p_value": 1.0 if collapsed else mbb["p_value"],
            }
            pooled_policies.append(row)
            if policy.name != "BASELINE_ALL":
                all_hypotheses.append(
                    {
                        "scope": "POOLED_TIMEFRAME",
                        "timeframe": tf,
                        "asset": "POOLED_10_ASSETS",
                        "policy": policy.name,
                        "n_selected": n_sel,
                        "coverage": row["coverage"],
                        "coverage_collapsed": collapsed,
                        "win_rate": row["win_rate"],
                        "ev80": row["ev80"],
                        "ev_lcb_95": row["ev_lcb_95"],
                        "p_value": row["p_value"],
                    }
                )

        tf_hyps = [h for h in all_hypotheses if h["timeframe"] == tf]
        tf_corr = apply_multiple_testing_corrections([h["p_value"] for h in tf_hyps], alpha=0.05)
        bh_tf_surv = 0
        bonf_tf_surv = 0
        for h_item, c_item in zip(tf_hyps, tf_corr):
            h_item["tf_q_bh"] = c_item["q_bh"]
            h_item["tf_p_bonferroni"] = c_item["p_bonferroni"]
            h_item["tf_bh_significant"] = bool(
                c_item["bh_significant"]
                and not h_item["coverage_collapsed"]
                and (h_item["ev_lcb_95"] is not None and h_item["ev_lcb_95"] > 0.0)
            )
            h_item["tf_bonferroni_significant"] = bool(
                c_item["bonferroni_significant"]
                and not h_item["coverage_collapsed"]
                and (h_item["ev_lcb_95"] is not None and h_item["ev_lcb_95"] > 0.0)
            )
            if h_item["tf_bh_significant"]:
                bh_tf_surv += 1
            if h_item["tf_bonferroni_significant"]:
                bonf_tf_surv += 1

        timeframe_reports[tf] = {
            "timeframe": tf,
            "n_assets": len(per_asset),
            "total_oos_samples": int(len(py)),
            "breakeven_win_rate_80": round(BREAKEVEN_WIN_RATE_80, 6),
            "calibration_pooled": pooled_calibration,
            "loss_regime_pooled": {
                "anti_leakage_all_passed": tf_anti_leak_all_passed,
                "anti_leakage_max_diff": tf_anti_leak_max_diff,
                "regime_stats": pooled_regime_stats,
                "adverse_minus_non_adverse_loss_rate_pp": loss_delta_adverse_vs_non_adverse_pp,
            },
            "abstention_pooled": pooled_policies,
            "multiple_testing": {
                "n_hypotheses_tested": len(tf_hyps),
                "bh_fdr_survivors_ev_lcb_gt_0": bh_tf_surv,
                "bonferroni_survivors_ev_lcb_gt_0": bonf_tf_surv,
            },
            "per_asset": per_asset,
        }

    global_corr = apply_multiple_testing_corrections([h["p_value"] for h in all_hypotheses], alpha=0.05)
    global_bh_surv = 0
    global_bonf_surv = 0
    for h_item, c_item in zip(all_hypotheses, global_corr):
        h_item["global_q_bh"] = c_item["q_bh"]
        h_item["global_p_bonferroni"] = c_item["p_bonferroni"]
        ok_bh = bool(
            c_item["bh_significant"]
            and not h_item["coverage_collapsed"]
            and (h_item["ev_lcb_95"] is not None and h_item["ev_lcb_95"] > 0.0)
        )
        ok_bonf = bool(
            c_item["bonferroni_significant"]
            and not h_item["coverage_collapsed"]
            and (h_item["ev_lcb_95"] is not None and h_item["ev_lcb_95"] > 0.0)
        )
        h_item["global_bh_significant"] = ok_bh
        h_item["global_bonferroni_significant"] = ok_bonf
        if ok_bh:
            global_bh_surv += 1
        if ok_bonf:
            global_bonf_surv += 1

    return {
        "mode": FRONT_B_MODE,
        "experimental_profile": EXPERIMENTAL_PROFILE_MINIMAL_FROZEN,
        "guardrails": {
            "REAL_ORDERS": REAL_ORDERS,
            "LIVE_EXECUTION": LIVE_EXECUTION,
            "HOLDOUT": HOLDOUT_STATUS,
            "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
            "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
            "SYNTHETIC_DATA": SYNTHETIC_DATA,
            "MARTINGALE": MARTINGALE_POLICY,
            "DEV_CUT_INDEX": DEV_CUT_INDEX,
            "DEV_CUTOFF_MS": DEV_CUTOFF_MS,
        },
        "operational_decision": OPERATIONAL_DECISION,
        "payout": payout,
        "breakeven_win_rate_80": round(BREAKEVEN_WIN_RATE_80, 6),
        "global_multiple_testing": {
            "n_hypotheses_tested": len(all_hypotheses),
            "bh_fdr_survivors_ev_lcb_gt_0": global_bh_surv,
            "bonferroni_survivors_ev_lcb_gt_0": global_bonf_surv,
        },
        "timeframes": timeframe_reports,
    }
