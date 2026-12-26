"""Meta-Labeling causal, Seletor Inteligente de 8 Estados e Schema Prospectivo (Ciclo 3).

Garantias inegociáveis:
- Meta-modelo treinado exclusivamente no treino de cada fold.
- Proibição explícita de usar resultado da operação como feature de entrada.
- Classificação explícita em 8 estados operacionais; qualquer estado != OPORTUNIDADE_VALIDA retorna AGUARDAR.
- Schema prospectivo `observation_only` com todos os 11 campos obrigatórios (sem habilitar produção).
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression

SIGNAL_STATES: tuple[str, ...] = (
    "OPORTUNIDADE_VALIDA",
    "OPORTUNIDADE_FRACA",
    "SINAL_CONTRADITORIO",
    "DADOS_INSUFICIENTES",
    "MERCADO_LATERAL",
    "MOVIMENTO_SEM_CONFIRMACAO",
    "CANDLE_INCOMPLETO",
    "DADOS_ATRASADOS",
)

FORBIDDEN_OUTCOME_FEATURES: frozenset[str] = frozenset({
    "outcome",
    "win",
    "loss",
    "won",
    "y",
    "y_true",
    "label",
    "target",
    "next_close",
    "future_return",
    "pnl",
    "settled_outcome",
    "result",
})

PROSPECTIVE_REQUIRED_FIELDS: tuple[str, ...] = (
    "timestamp_ms",
    "symbol",
    "timeframe",
    "predicted_direction",
    "calibrated_probability",
    "triggered_engines",
    "decision_reasons",
    "reference_candle",
    "horizon_outcome",
    "latency_ms",
    "data_integrity_ok",
)


class CausalMetaLabeler:
    """Meta-modelo linear regularizado para estimar P(sinal primário correto | contexto causal)."""

    def __init__(self, *, c_reg: float = 0.5, min_samples: int = 80) -> None:
        self.c_reg = float(c_reg)
        self.min_samples = int(max(20, min_samples))
        self._model: LogisticRegression | None = None
        self._medians: np.ndarray | None = None
        self._scales: np.ndarray | None = None
        self._feature_names: tuple[str, ...] = ()
        self._fitted: bool = False

    def fit(
        self,
        meta_features: np.ndarray,
        primary_probs: np.ndarray,
        y_binary: np.ndarray,
        *,
        feature_names: Sequence[str] | None = None,
    ) -> "CausalMetaLabeler":
        """Treina exclusivamente em dados do fold de treino, validando ausência de leakage."""
        if feature_names is not None:
            for name in feature_names:
                norm = str(name).strip().lower()
                if norm in FORBIDDEN_OUTCOME_FEATURES:
                    raise ValueError(f"Feature proibida (vazamento de resultado): {name}")
            self._feature_names = tuple(str(n) for n in feature_names)

        X = np.asarray(meta_features, dtype=float)
        p = np.asarray(primary_probs, dtype=float)
        y = np.asarray(y_binary, dtype=float)
        if X.ndim != 2 or len(X) != len(p) or len(p) != len(y):
            raise ValueError("Dimensões inconsistentes para CausalMetaLabeler.fit")

        valid = np.isfinite(p) & ((y == 0.0) | (y == 1.0)) & (p != 0.5)
        self._model = None
        self._fitted = False
        if int(np.sum(valid)) < self.min_samples:
            self._fitted = True
            return self

        Xv = X[valid]
        pv = p[valid]
        yv = y[valid]
        # Rótulo meta: 1 se a direção prevista pelo modelo primário acertou, 0 caso contrário
        y_meta = (((pv > 0.5) & (yv == 1.0)) | ((pv < 0.5) & (yv == 0.0))).astype(int)
        if len(np.unique(y_meta)) < 2:
            self._fitted = True
            return self

        # Imputação e padronização calculadas EXCLUSIVAMENTE no treino
        medians = np.nanmedian(Xv, axis=0)
        medians = np.where(np.isfinite(medians), medians, 0.0)
        X_imp = np.where(np.isfinite(Xv), Xv, medians[None, :])
        scales = np.std(X_imp, axis=0)
        scales = np.where(np.isfinite(scales) & (scales > 1e-9), scales, 1.0)
        X_std = np.clip((X_imp - medians[None, :]) / scales[None, :], -6.0, 6.0)

        mod = LogisticRegression(C=self.c_reg, max_iter=300)
        mod.fit(X_std, y_meta)
        self._model = mod
        self._medians = medians
        self._scales = scales
        self._fitted = True
        return self

    def predict_correctness_prob(self, meta_features: np.ndarray) -> np.ndarray:
        """Retorna P(sinal primário correto) em [0.001, 0.999]; NaN se não ajustado."""
        X = np.asarray(meta_features, dtype=float)
        if X.ndim == 1:
            X = X.reshape(1, -1)
        out = np.full(len(X), np.nan, dtype=float)
        if not self._fitted or self._model is None or self._medians is None or self._scales is None:
            return out
        if X.shape[1] != len(self._medians):
            raise ValueError("Número de features incompatível no CausalMetaLabeler.predict")
        X_imp = np.where(np.isfinite(X), X, self._medians[None, :])
        X_std = np.clip((X_imp - self._medians[None, :]) / self._scales[None, :], -6.0, 6.0)
        probs = self._model.predict_proba(X_std)[:, 1]
        out[:] = np.clip(probs, 0.001, 0.999)
        return out

    @property
    def is_ready(self) -> bool:
        return bool(self._fitted and self._model is not None)


def classify_signal_state(
    *,
    prob_up: float | None,
    candle_complete: bool = True,
    feed_delay_ms: int = 0,
    max_delay_ms: int = 10_000,
    bars_available: int = 100,
    min_bars_required: int = 20,
    regime_label: str = "UNKNOWN",
    min_prob_edge: float = 0.0556,
    mtf_confluence_score: float | None = None,
    cross_asset_confirmation: float | None = None,
    cross_asset_divergence: float | None = None,
    false_breakout_up: float | None = None,
    false_breakout_down: float | None = None,
    meta_label_score: float | None = None,
    min_meta_score: float = 0.52,
    timeframe_guard_allow: bool = True,
    timeframe_guard_reason: str | None = None,
) -> dict[str, Any]:
    """Classifica candidato a sinal em um dos 8 estados explícitos (fail-closed -> AGUARDAR)."""
    reasons: list[str] = []

    if not candle_complete:
        return {
            "state": "CANDLE_INCOMPLETO",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": None,
            "reasons": ["CANDLE_INCOMPLETO"],
        }

    if int(feed_delay_ms) > int(max_delay_ms):
        return {
            "state": "DADOS_ATRASADOS",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": None,
            "reasons": [f"FEED_DELAY_MS={int(feed_delay_ms)}>{int(max_delay_ms)}"],
        }

    if (
        int(bars_available) < int(min_bars_required)
        or prob_up is None
        or isinstance(prob_up, bool)
        or not math.isfinite(float(prob_up))
        or float(prob_up) < 0.0
        or float(prob_up) > 1.0
    ):
        return {
            "state": "DADOS_INSUFICIENTES",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": None,
            "reasons": ["DADOS_INSUFICIENTES_OU_PROB_INVALIDA"],
        }

    prob = float(prob_up)
    edge = abs(prob - 0.5)
    direction = "COMPRA" if prob > 0.5 else ("VENDA" if prob < 0.5 else None)

    if regime_label in ("SIDEWAYS_LOW_VOL", "SIDEWAYS_HIGH_VOL"):
        return {
            "state": "MERCADO_LATERAL",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": direction,
            "reasons": [f"REGIME={regime_label}"],
        }

    # Contradições explícitas (falso rompimento ou divergência forte MTF / Cross-Asset)
    if direction == "COMPRA" and false_breakout_up == 1.0:
        reasons.append("FALSE_BREAKOUT_UP")
    if direction == "VENDA" and false_breakout_down == 1.0:
        reasons.append("FALSE_BREAKOUT_DOWN")
    if mtf_confluence_score is not None and math.isfinite(float(mtf_confluence_score)):
        if (direction == "COMPRA" and float(mtf_confluence_score) < -0.25) or (
            direction == "VENDA" and float(mtf_confluence_score) > 0.25
        ):
            reasons.append("MTF_DIVERGENCE")
    if cross_asset_divergence is not None and math.isfinite(float(cross_asset_divergence)) and float(cross_asset_divergence) >= 2.5:
        reasons.append("CROSS_ASSET_DIVERGENCE")
    if reasons:
        return {
            "state": "SINAL_CONTRADITORIO",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": direction,
            "reasons": reasons,
        }

    # Falta de confirmação (meta-label, peer confirmation ou timeframe guard)
    if meta_label_score is not None and math.isfinite(float(meta_label_score)) and float(meta_label_score) < float(min_meta_score):
        reasons.append(f"META_LABEL_BELOW_{min_meta_score:.2f}")
    if cross_asset_confirmation is not None and math.isfinite(float(cross_asset_confirmation)) and float(cross_asset_confirmation) < -0.5:
        reasons.append("CROSS_ASSET_UNCONFIRMED")
    if not timeframe_guard_allow:
        reasons.append(timeframe_guard_reason or "TIMEFRAME_GUARD_BLOCK")
    if reasons:
        return {
            "state": "MOVIMENTO_SEM_CONFIRMACAO",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": direction,
            "reasons": reasons,
        }

    if edge < float(min_prob_edge) or direction is None:
        return {
            "state": "OPORTUNIDADE_FRACA",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": direction,
            "reasons": [f"EDGE={edge:.4f}<{float(min_prob_edge):.4f}"],
        }

    return {
        "state": "OPORTUNIDADE_VALIDA",
        "decision": direction,
        "allow": True,
        "direction": direction,
        "reasons": ["ALL_CAUSAL_CHECKS_PASSED"],
    }


def build_prospective_observation_record(
    *,
    timestamp_ms: int,
    symbol: str,
    timeframe: str,
    predicted_direction: str,
    calibrated_probability: float | None,
    triggered_engines: Sequence[str],
    decision_reasons: Sequence[str],
    reference_candle: Mapping[str, Any],
    horizon_outcome: str | None = None,
    latency_ms: float | None = None,
    data_integrity_ok: bool = True,
    signal_state: str = "OPORTUNIDADE_FRACA",
) -> dict[str, Any]:
    """Constrói registro prospectivo `observation_only` com todos os 11 campos obrigatórios (Seção 11)."""
    prob_clean = (
        round(float(calibrated_probability), 6)
        if calibrated_probability is not None and not isinstance(calibrated_probability, bool) and math.isfinite(float(calibrated_probability))
        else None
    )
    lat_clean = (
        round(float(latency_ms), 2)
        if latency_ms is not None and not isinstance(latency_ms, bool) and math.isfinite(float(latency_ms))
        else None
    )
    candle_snap = {
        "open_time_ms": int(reference_candle.get("open_time_ms", timestamp_ms)),
        "open": float(reference_candle.get("open", 0.0)),
        "high": float(reference_candle.get("high", 0.0)),
        "low": float(reference_candle.get("low", 0.0)),
        "close": float(reference_candle.get("close", 0.0)),
        "complete": bool(reference_candle.get("complete", False)),
    }
    record: dict[str, Any] = {
        "mode": "observation_only",
        "real_order_executed": False,
        "live_collection_enabled": False,
        "signal_state": signal_state if signal_state in SIGNAL_STATES else "DADOS_INSUFICIENTES",
        "timestamp_ms": int(timestamp_ms),
        "symbol": str(symbol),
        "timeframe": str(timeframe),
        "predicted_direction": str(predicted_direction),
        "calibrated_probability": prob_clean,
        "triggered_engines": [str(e) for e in triggered_engines],
        "decision_reasons": [str(r) for r in decision_reasons],
        "reference_candle": candle_snap,
        "horizon_outcome": None if horizon_outcome is None else str(horizon_outcome),
        "latency_ms": lat_clean,
        "data_integrity_ok": bool(data_integrity_ok),
    }
    return record
