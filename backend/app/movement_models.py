"""7 Modelos Especializados por Tipo de Movimento (Ciclo 32 — TITAN VISION AI).

Modelos independentes:
1. 1_trend_continuation
2. 2_reversal
3. 3_true_breakout
4. 4_false_breakout
5. 5_compression_expansion
6. 6_sideways_mean_reversion
7. 7_regime_transition

Cada modelo possui features próprias, máscara de elegibilidade causal própria (produz AGUARDAR fora
do seu cenário), calibração Platt in-fold, critérios de abstenção e auditoria individual de LOSS.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from app.forensic_audit import autopsy_prediction_error

MOVEMENT_MODEL_TYPES: tuple[str, ...] = (
    "1_trend_continuation",
    "2_reversal",
    "3_true_breakout",
    "4_false_breakout",
    "5_compression_expansion",
    "6_sideways_mean_reversion",
    "7_regime_transition",
)


@dataclass(frozen=True)
class MovementModelSpec:
    model_id: str
    description: str
    feature_names: tuple[str, ...]
    min_prob_edge: float = 0.0556  # breakeven 80% payout (55.56%)
    min_train_samples: int = 80
    l2_c: float = 0.25


MOVEMENT_MODEL_SPECS: dict[str, MovementModelSpec] = {
    "1_trend_continuation": MovementModelSpec(
        model_id="1_trend_continuation",
        description="Continuação de tendência em regime direcional estabelecido.",
        feature_names=("ret_2", "ret_8", "ret_20", "slope_10", "slope_accel_5_15", "dir_persistence_5", "close_pos_in_bar"),
    ),
    "2_reversal": MovementModelSpec(
        model_id="2_reversal",
        description="Reversão após desaceleração ou sobre-extensão de curto prazo.",
        feature_names=("ret_2", "ret_3", "slope_10", "slope_accel_5_15", "velocity_delta_3", "return_asymmetry_12", "close_pos_in_bar"),
    ),
    "3_true_breakout": MovementModelSpec(
        model_id="3_true_breakout",
        description="Rompimento verdadeiro com expansão de volatilidade e amplitude.",
        feature_names=("breakout_up_10", "breakout_down_10", "dist_prev_high_10", "dist_prev_low_10", "rel_range_10", "vol_comp_exp_ratio", "close_pos_in_bar"),
    ),
    "4_false_breakout": MovementModelSpec(
        model_id="4_false_breakout",
        description="Falso rompimento (rejeição próxima a máxima/mínima de 10 barras).",
        feature_names=("dist_prev_high_10", "dist_prev_low_10", "close_pos_in_bar", "rel_range_10", "ret_2", "velocity_delta_3", "dir_persistence_5"),
    ),
    "5_compression_expansion": MovementModelSpec(
        model_id="5_compression_expansion",
        description="Expansão direcional após compressão de volatilidade.",
        feature_names=("vol_comp_exp_ratio", "vol_transition_zscore", "rvol_10", "rvol_30", "rel_range_10", "ret_3", "slope_10"),
    ),
    "6_sideways_mean_reversion": MovementModelSpec(
        model_id="6_sideways_mean_reversion",
        description="Reversão à média em mercado lateral próximo a suporte/resistência.",
        feature_names=("dist_support_20", "dist_resistance_20", "ret_2", "ret_3", "close_pos_in_bar", "return_asymmetry_12", "dir_persistence_5"),
    ),
    "7_regime_transition": MovementModelSpec(
        model_id="7_regime_transition",
        description="Movimento durante transição de regime de volatilidade/tendência.",
        feature_names=("vol_transition_zscore", "vol_comp_exp_ratio", "slope_accel_5_15", "velocity_delta_3", "rel_range_10", "ret_3", "return_asymmetry_12"),
    ),
}


def build_movement_eligibility_mask(
    model_id: str,
    X: np.ndarray,
    feature_names: Sequence[str],
    primary_regimes: Sequence[str] | np.ndarray,
    active_tags: Sequence[tuple[str, ...]] | None = None,
) -> np.ndarray:
    """Máscara causal de elegibilidade: fora do cenário do modelo, produz AGUARDAR."""
    mat = np.asarray(X, dtype=np.float64)
    n = len(mat)
    if n == 0:
        return np.zeros(0, dtype=bool)
    reg = np.asarray(primary_regimes, dtype=object)
    idx_map = {str(nm): i for i, nm in enumerate(feature_names)}

    def _col(nm: str, default: float = 0.0) -> np.ndarray:
        i = idx_map.get(nm)
        return mat[:, i] if i is not None else np.full(n, default, dtype=np.float64)

    def _has_tag(tag: str) -> np.ndarray:
        if active_tags is None:
            return reg == tag
        return np.asarray([tag in t for t in active_tags], dtype=bool)

    if model_id == "1_trend_continuation":
        return (reg == "TENDENCIA_ALTA") | (reg == "TENDENCIA_BAIXA")
    if model_id == "2_reversal":
        return _has_tag("REVERSAO") | (np.abs(_col("velocity_delta_3")) > 1.5 * (_col("rvol_30") + 1e-6))
    if model_id == "3_true_breakout":
        brk = (_col("breakout_up_10") > 0.5) | (_col("breakout_down_10") > 0.5)
        return brk & (_col("rel_range_10") >= 1.0)
    if model_id == "4_false_breakout":
        near_ext = (np.abs(_col("dist_prev_high_10")) <= 0.0015) | (np.abs(_col("dist_prev_low_10")) <= 0.0015)
        mid_reject = (_col("close_pos_in_bar") >= 0.25) & (_col("close_pos_in_bar") <= 0.75)
        return near_ext & mid_reject
    if model_id == "5_compression_expansion":
        return _has_tag("COMPRESSAO") | _has_tag("EXPANSAO") | (_col("vol_comp_exp_ratio") < 0.80) | (_col("vol_comp_exp_ratio") > 1.25)
    if model_id == "6_sideways_mean_reversion":
        return (reg == "MERCADO_LATERAL") | _has_tag("BAIXA_VOLATILIDADE")
    if model_id == "7_regime_transition":
        return (reg == "TRANSICAO_DE_REGIME") | _has_tag("TRANSICAO_DE_REGIME") | (np.abs(_col("vol_transition_zscore")) >= 1.2)
    raise ValueError(f"Unknown movement model_id: {model_id!r}")


class SpecializedMovementModel:
    """Modelo especializado por tipo de movimento com calibração Platt in-fold e abstenção estrita."""

    def __init__(self, spec: MovementModelSpec) -> None:
        self.spec = spec
        self._scaler = StandardScaler()
        self._clf = LogisticRegression(C=spec.l2_c, max_iter=300, random_state=42)
        self._platt = LogisticRegression(C=1.0, max_iter=200, random_state=42)
        self._fitted = False
        self._platt_fitted = False
        self._col_indices: list[int] = []

    def fit(
        self,
        X_train: np.ndarray,
        y_train: np.ndarray,
        feature_names: Sequence[str],
        elig_train: np.ndarray,
        *,
        X_cal: np.ndarray | None = None,
        y_cal: np.ndarray | None = None,
        elig_cal: np.ndarray | None = None,
    ) -> "SpecializedMovementModel":
        name_map = {str(nm): i for i, nm in enumerate(feature_names)}
        self._col_indices = [name_map[nm] for nm in self.spec.feature_names if nm in name_map]
        if not self._col_indices:
            self._fitted = False
            return self

        mask = np.asarray(elig_train, dtype=bool) & ((y_train == 0) | (y_train == 1))
        if int(np.sum(mask)) < self.spec.min_train_samples:
            self._fitted = False
            return self

        y_sub = np.asarray(y_train[mask], dtype=np.int64)
        if len(np.unique(y_sub)) < 2:
            self._fitted = False
            return self

        X_sub = np.asarray(X_train[mask][:, self._col_indices], dtype=np.float64)
        X_sub = np.where(np.isfinite(X_sub), X_sub, 0.0)
        Xs = self._scaler.fit_transform(X_sub)
        self._clf.fit(Xs, y_sub)
        self._fitted = True

        # In-fold Platt calibration strictly on calibration split (never test!)
        self._platt_fitted = False
        if X_cal is not None and y_cal is not None and elig_cal is not None:
            cmask = np.asarray(elig_cal, dtype=bool) & ((y_cal == 0) | (y_cal == 1))
            if int(np.sum(cmask)) >= 30 and len(np.unique(y_cal[cmask])) >= 2:
                Xc = np.asarray(X_cal[cmask][:, self._col_indices], dtype=np.float64)
                Xc = np.where(np.isfinite(Xc), Xc, 0.0)
                raw_p = self._clf.predict_proba(self._scaler.transform(Xc))[:, 1]
                raw_p = np.clip(raw_p, 1e-6, 1.0 - 1e-6)
                logits = np.log(raw_p / (1.0 - raw_p)).reshape(-1, 1)
                self._platt.fit(logits, np.asarray(y_cal[cmask], dtype=np.int64))
                self._platt_fitted = True

        return self

    def predict(
        self,
        X_test: np.ndarray,
        elig_test: np.ndarray,
        *,
        is_uncertain: np.ndarray | None = None,
        min_prob_edge: float | None = None,
    ) -> dict[str, Any]:
        n = len(X_test)
        edge_req = self.spec.min_prob_edge if min_prob_edge is None else float(min_prob_edge)
        prob_raw = np.full(n, 0.5, dtype=np.float64)
        prob_cal = np.full(n, 0.5, dtype=np.float64)
        signals = np.full(n, "AGUARDAR", dtype=object)
        reasons = np.full(n, "MODEL_NOT_FITTED", dtype=object)

        if not self._fitted or n == 0:
            return {
                "model_id": self.spec.model_id,
                "prob_raw": prob_raw,
                "prob_cal": prob_cal,
                "signals": signals,
                "reasons": reasons,
            }

        elig = np.asarray(elig_test, dtype=bool)
        unc = np.zeros(n, dtype=bool) if is_uncertain is None else np.asarray(is_uncertain, dtype=bool)

        X_sub = np.asarray(X_test[:, self._col_indices], dtype=np.float64)
        X_sub = np.where(np.isfinite(X_sub), X_sub, 0.0)
        p_r = self._clf.predict_proba(self._scaler.transform(X_sub))[:, 1]
        prob_raw[:] = np.clip(p_r, 1e-6, 1.0 - 1e-6)

        if self._platt_fitted:
            logits = np.log(prob_raw / (1.0 - prob_raw)).reshape(-1, 1)
            prob_cal[:] = np.clip(self._platt.predict_proba(logits)[:, 1], 1e-6, 1.0 - 1e-6)
        else:
            prob_cal[:] = prob_raw

        reasons[:] = "LOW_CONFIDENCE"
        reasons[~elig] = "OUT_OF_SCENARIO"
        # Note: 7_regime_transition specifically studies transition bars, while models 1..6 abstain on uncertain regimes
        if self.spec.model_id != "7_regime_transition":
            reasons[elig & unc] = "UNCERTAIN_REGIME"
            active = elig & (~unc)
        else:
            active = elig

        buy_mask = active & (prob_cal >= (0.5 + edge_req))
        sell_mask = active & (prob_cal <= (0.5 - edge_req))
        signals[buy_mask] = "COMPRA"
        signals[sell_mask] = "VENDA"
        reasons[buy_mask | sell_mask] = "SIGNAL_ELIGIBLE"

        return {
            "model_id": self.spec.model_id,
            "prob_raw": prob_raw,
            "prob_cal": prob_cal,
            "signals": signals,
            "reasons": reasons,
        }


def autopsy_model_losses(
    *,
    model_id: str,
    symbol: str,
    timeframe: str,
    horizon: int,
    signals: Sequence[str] | np.ndarray,
    prob_cal: Sequence[float] | np.ndarray,
    y_true: Sequence[int] | np.ndarray,
    regimes: Sequence[str] | np.ndarray,
    entry_closes: Sequence[float] | np.ndarray,
    exit_closes: Sequence[float] | np.ndarray,
    max_records: int = 200,
) -> list[dict[str, Any]]:
    """Executa autópsia individual de LOSS produzidos por um modelo especializado."""
    autopsies: list[dict[str, Any]] = []
    for i in range(len(signals)):
        sig = str(signals[i])
        if sig not in ("COMPRA", "VENDA"):
            continue
        yt = int(y_true[i])
        if yt not in (0, 1):
            continue
        is_win = (sig == "COMPRA" and yt == 1) or (sig == "VENDA" and yt == 0)
        if is_win:
            continue
        p = float(prob_cal[i])
        p_dir = p if sig == "COMPRA" else (1.0 - p)
        rec = {
            "id": f"{model_id}:{symbol}:{timeframe}:H{horizon}:{i}",
            "symbol": symbol,
            "timeframe": timeframe,
            "horizon": int(horizon),
            "model": model_id,
            "regime_state": str(regimes[i]),
            "direction": sig,
            "result": "LOSS",
            "entry_close": float(entry_closes[i]),
            "exit_close": float(exit_closes[i]),
            "directional_probability": p_dir,
        }
        autopsies.append(autopsy_prediction_error(rec))
        if len(autopsies) >= max_records:
            break
    return autopsies
