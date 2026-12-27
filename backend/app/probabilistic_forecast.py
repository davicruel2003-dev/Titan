"""Motor de previsão probabilística calibrada — Ciclo 66 (TITAN VISION AI).

Produz probabilidades calibradas no simplex de 3 classes (alta, baixa, empate),
além de incerteza (entropia normalizada), probabilidade de movimento insuficiente
e expectativa líquida (EV) exata para payout e custos configuráveis.

Regra econômica explícita: probabilidade alta != vantagem econômica.
Para payout = 80% e custo = 0, o breakeven exato sem empates é 55,5556%.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

DEFAULT_PAYOUT_RATE = 0.80
LOG_3 = math.log(3.0)


def compute_net_ev(
    p_up: float,
    p_down: float,
    p_tie: float,
    direction: str,
    *,
    payout: float = DEFAULT_PAYOUT_RATE,
    cost_rate: float = 0.0,
) -> float:
    """Expectativa líquida exata para opção binária com reembolso em empate (PnL=0 no empate).

    EV_COMPRA = p_up * payout - p_down * 1.0 - cost_rate
    EV_VENDA  = p_down * payout - p_up * 1.0 - cost_rate
    """
    _ = p_tie  # empate tem retorno 0.0
    side = str(direction or "").upper()
    if side == "COMPRA":
        return float(p_up) * float(payout) - float(p_down) - float(cost_rate)
    if side == "VENDA":
        return float(p_down) * float(payout) - float(p_up) - float(cost_rate)
    return 0.0


def normalized_entropy_3(p_up: float, p_down: float, p_tie: float) -> float:
    """Entropia de Shannon normalizada em [0, 1] para o simplex (p_up, p_down, p_tie)."""
    probs = (max(0.0, float(p_up)), max(0.0, float(p_down)), max(0.0, float(p_tie)))
    s = sum(probs)
    if s <= 0.0:
        return 1.0
    h = 0.0
    for p in probs:
        q = p / s
        if q > 1e-15:
            h -= q * math.log(q)
    return float(min(1.0, max(0.0, h / LOG_3)))


@dataclass(frozen=True)
class ProbabilisticForecast:
    p_up: float
    p_down: float
    p_tie: float
    uncertainty: float
    p_insufficient_move: float
    recommended_direction: str
    net_ev_compra: float
    net_ev_venda: float
    net_ev: float
    payout: float
    cost_rate: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "p_up": round(self.p_up, 6),
            "p_down": round(self.p_down, 6),
            "p_tie": round(self.p_tie, 6),
            "simplex_sum": round(self.p_up + self.p_down + self.p_tie, 6),
            "uncertainty": round(self.uncertainty, 6),
            "p_insufficient_move": round(self.p_insufficient_move, 6),
            "recommended_direction": self.recommended_direction,
            "net_ev_compra": round(self.net_ev_compra, 6),
            "net_ev_venda": round(self.net_ev_venda, 6),
            "net_ev": round(self.net_ev, 6),
            "payout": self.payout,
            "cost_rate": self.cost_rate,
        }


class CausalProbabilisticForecaster:
    """Estimador probabilístico 3-classes (DOWN=0, TIE=1, UP=2) + movimento insuficiente.

    Treinado exclusivamente em dados passados (treino do fold) com regularização L2.
    """

    def __init__(self, *, l2_c: float = 0.1, min_move_bps: float = 1.0) -> None:
        self.l2_c = float(l2_c)
        self.min_move_bps = float(min_move_bps)
        self._scaler = StandardScaler()
        self._clf_3: LogisticRegression | None = None
        self._clf_insuff: LogisticRegression | None = None
        self._fallback_probs = np.array([0.495, 0.010, 0.495], dtype=float)
        self._fallback_insuff = 0.25
        self._classes_3: np.ndarray = np.array([0, 1, 2], dtype=int)
        self._fitted = False

    def fit(self, X: np.ndarray, ret_next: np.ndarray) -> "CausalProbabilisticForecaster":
        X_arr = np.asarray(X, dtype=float)
        r_arr = np.asarray(ret_next, dtype=float)
        ok = np.all(np.isfinite(X_arr), axis=1) & np.isfinite(r_arr)
        Xf = X_arr[ok]
        rf = r_arr[ok]
        if len(Xf) < 40:
            self._fitted = False
            return self

        # Classes: 0=DOWN, 1=TIE (exact zero return), 2=UP
        y3 = np.where(rf > 0.0, 2, np.where(rf < 0.0, 0, 1)).astype(int)
        thr = self.min_move_bps / 10_000.0
        y_insuff = (np.abs(rf) < thr).astype(int)

        counts = np.bincount(y3, minlength=3).astype(float)
        self._fallback_probs = (counts + 1.0) / (float(len(y3)) + 3.0)
        self._fallback_insuff = float(np.mean(y_insuff))

        Xs = self._scaler.fit_transform(Xf)
        uniq = np.unique(y3)
        if len(uniq) >= 2:
            clf = LogisticRegression(C=self.l2_c, max_iter=300, solver="lbfgs")
            clf.fit(Xs, y3)
            self._clf_3 = clf
            self._classes_3 = clf.classes_.astype(int)
        else:
            self._clf_3 = None

        if len(np.unique(y_insuff)) >= 2:
            clf_i = LogisticRegression(C=self.l2_c, max_iter=300, solver="lbfgs")
            clf_i.fit(Xs, y_insuff)
            self._clf_insuff = clf_i
        else:
            self._clf_insuff = None

        self._fitted = True
        return self

    def predict_proba_matrix(self, X: np.ndarray) -> dict[str, np.ndarray]:
        X_arr = np.asarray(X, dtype=float)
        n = len(X_arr)
        p_down = np.full(n, self._fallback_probs[0], dtype=float)
        p_tie = np.full(n, self._fallback_probs[1], dtype=float)
        p_up = np.full(n, self._fallback_probs[2], dtype=float)
        p_insuff = np.full(n, self._fallback_insuff, dtype=float)

        if self._fitted and n > 0:
            ok = np.all(np.isfinite(X_arr), axis=1)
            if np.any(ok):
                Xs = self._scaler.transform(X_arr[ok])
                if self._clf_3 is not None:
                    raw = self._clf_3.predict_proba(Xs)
                    full = np.zeros((len(Xs), 3), dtype=float)
                    for col_idx, cls in enumerate(self._classes_3):
                        if 0 <= cls <= 2:
                            full[:, cls] = raw[:, col_idx]
                    # Garantir invariante do simplex estritamente
                    full = np.clip(full, 1e-6, 1.0)
                    full /= np.sum(full, axis=1, keepdims=True)
                    p_down[ok] = full[:, 0]
                    p_tie[ok] = full[:, 1]
                    p_up[ok] = full[:, 2]
                if self._clf_insuff is not None:
                    p_insuff[ok] = np.clip(self._clf_insuff.predict_proba(Xs)[:, 1], 1e-6, 1.0 - 1e-6)

        # Garantir simplex exato mesmo em fallback
        tot = p_down + p_tie + p_up
        p_down /= tot
        p_tie /= tot
        p_up /= tot

        unc = np.array(
            [normalized_entropy_3(p_up[i], p_down[i], p_tie[i]) for i in range(n)],
            dtype=float,
        )
        return {
            "p_up": p_up,
            "p_down": p_down,
            "p_tie": p_tie,
            "uncertainty": unc,
            "p_insufficient_move": p_insuff,
        }

    def forecast_single(
        self,
        x_row: np.ndarray,
        *,
        payout: float = DEFAULT_PAYOUT_RATE,
        cost_rate: float = 0.0,
    ) -> ProbabilisticForecast:
        mat = self.predict_proba_matrix(np.asarray(x_row, dtype=float).reshape(1, -1))
        pu = float(mat["p_up"][0])
        pd = float(mat["p_down"][0])
        pt = float(mat["p_tie"][0])
        unc = float(mat["uncertainty"][0])
        pins = float(mat["p_insufficient_move"][0])
        ev_c = compute_net_ev(pu, pd, pt, "COMPRA", payout=payout, cost_rate=cost_rate)
        ev_v = compute_net_ev(pu, pd, pt, "VENDA", payout=payout, cost_rate=cost_rate)
        if ev_c > 0.0 and ev_c >= ev_v:
            rec = "COMPRA"
            ev = ev_c
        elif ev_v > 0.0 and ev_v > ev_c:
            rec = "VENDA"
            ev = ev_v
        else:
            rec = "AGUARDAR"
            ev = max(ev_c, ev_v)
        return ProbabilisticForecast(
            p_up=pu,
            p_down=pd,
            p_tie=pt,
            uncertainty=unc,
            p_insufficient_move=pins,
            recommended_direction=rec,
            net_ev_compra=ev_c,
            net_ev_venda=ev_v,
            net_ev=ev,
            payout=float(payout),
            cost_rate=float(cost_rate),
        )


# =============================================================================
# Cycle 79: Temporal Split Conformal, Shrinkage Calibration & 7-Condition Gate
# =============================================================================

class TemporalSplitConformal3Class:
    """Split conformal estritamente cronológico para 3 classes (DOWN=0, FLAT=1, UP=2).

    Nunca embaralha o tempo. Não é garantia de lucro: conjuntos multi-classe viram AGUARDAR.
    """

    CLASS_NAMES = (0, 1, 2)
    LABEL_MAP = {0: "DOWN", 1: "FLAT", 2: "UP"}

    def __init__(self, *, alpha: float = 0.20) -> None:
        self.alpha = min(0.50, max(0.01, float(alpha)))
        self._q_hat: float = 1.0
        self._n_cal: int = 0

    def calibrate(self, probs_3: np.ndarray, y_true: np.ndarray) -> "TemporalSplitConformal3Class":
        P = np.asarray(probs_3, dtype=float)
        y = np.asarray(y_true, dtype=int)
        n = len(y)
        self._n_cal = n
        if n == 0 or P.ndim != 2 or P.shape[1] != 3:
            self._q_hat = 1.0
            return self
        scores = np.array([1.0 - float(np.clip(P[i, int(y[i])], 0.0, 1.0)) for i in range(n)], dtype=float)
        level = min(1.0, math.ceil((n + 1) * (1.0 - self.alpha)) / n)
        self._q_hat = float(np.quantile(scores, level))
        return self

    def predict_sets(self, probs_3: np.ndarray) -> list[dict[str, Any]]:
        P = np.asarray(probs_3, dtype=float)
        out: list[dict[str, Any]] = []
        threshold = 1.0 - self._q_hat
        for i in range(len(P)):
            pset = [self.LABEL_MAP[c] for c in self.CLASS_NAMES if float(P[i, c]) >= threshold]
            if len(pset) == 1 and pset[0] == "UP":
                action = "COMPRA"
            elif len(pset) == 1 and pset[0] == "DOWN":
                action = "VENDA"
            else:
                action = "AGUARDAR"
            out.append(
                {
                    "prediction_set": pset,
                    "singleton": len(pset) == 1,
                    "action": action,
                    "q_hat": round(self._q_hat, 6),
                }
            )
        return out


def compute_ev_lower_confidence_bound(
    ev_samples: np.ndarray,
    *,
    z_score: float = 1.959964,
) -> dict[str, float | int]:
    """Calcula média e limite inferior de confiança (LCB) do EV líquido."""
    arr = np.asarray(ev_samples, dtype=float)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n == 0:
        return {"n": 0, "mean_ev": 0.0, "se": 0.0, "lcb": -1.0, "ucb": 0.0}
    mean_ev = float(np.mean(arr))
    se = float(np.std(arr, ddof=1) / math.sqrt(n)) if n > 1 else 1.0
    return {
        "n": int(n),
        "mean_ev": round(mean_ev, 6),
        "se": round(se, 6),
        "lcb": round(mean_ev - z_score * se, 6),
        "ucb": round(mean_ev + z_score * se, 6),
    }


def evaluate_economic_selection(
    *,
    data_integrity_ok: bool,
    candle_closed: bool,
    sync_valid: bool,
    calibration_ece: float,
    ev_lcb: float,
    coverage: float,
    external_validation_survived: bool,
    candidate_direction: str = "AGUARDAR",
    max_ece: float = 0.05,
    min_coverage: float = 0.02,
) -> dict[str, Any]:
    """Regra obrigatória de seleção econômica com 7 condições (Ciclo 79).

    Qualquer falha em uma das 7 condições resulta obrigatoriamente em AGUARDAR.
    """
    checks = {
        "1_data_integrity": bool(data_integrity_ok),
        "2_candle_closed": bool(candle_closed),
        "3_sync_valid": bool(sync_valid),
        "4_calibration_adequate": bool(math.isfinite(calibration_ece) and calibration_ece <= max_ece),
        "5_positive_net_ev_lcb": bool(math.isfinite(ev_lcb) and ev_lcb > 0.0),
        "6_non_collapsed_coverage": bool(math.isfinite(coverage) and coverage >= min_coverage),
        "7_external_validation_survived": bool(external_validation_survived),
    }
    failed = [k for k, ok in checks.items() if not ok]
    all_passed = len(failed) == 0 and candidate_direction in ("COMPRA", "VENDA")
    decision = candidate_direction if all_passed else "AGUARDAR"
    return {
        "decision": decision,
        "experimental_candidate_approved": all_passed,
        "checks": checks,
        "failed_conditions": failed,
        "auto_approved_live": False,
    }
