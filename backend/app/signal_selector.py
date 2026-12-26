"""Meta-Labeling causal, Seletor Inteligente de 8 Estados e Schema Prospectivo (Ciclos 3 e 4).

Garantias inegociaveis:
- Meta-modelo treinado exclusivamente no treino de cada fold.
- Proibicao explicita de usar resultado da operacao, barreiras futuras ou expiracao como feature.
- Classificacao explicita nos 8 estados operacionais (Ciclo 3) + tags granulares de qualidade (Ciclo 4).
- Qualquer estado != OPORTUNIDADE_VALIDA retorna AGUARDAR (fail-closed).
- Schema prospectivo `observation_only` com todos os campos obrigatorios (Ciclos 3 e 4), sem habilitar producao.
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

OPPORTUNITY_TAGS: tuple[str, ...] = (
    "SINAL_FORTE",
    "SINAL_MODERADO",
    "SINAL_FRACO",
    "TENDENCIA_CONFIRMADA",
    "REVERSAO_CONFIRMADA",
    "MERCADO_LATERAL",
    "RUIDO_EXCESSIVO",
    "DIVERGENCIA_ENTRE_MOTORES",
    "DADOS_INCOMPLETOS",
    "CANDLE_ATRASADO",
    "HORIZONTE_SEM_VANTAGEM",
    "OPORTUNIDADE_SEM_EV_POSITIVO",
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
    "future_win",
    "future_loss",
    "future_high",
    "future_low",
    "future_close",
    "pnl",
    "settled_outcome",
    "result",
    "triple_barrier_label",
    "barrier_outcome",
    "expiry_candle",
    "expiry_close",
    "vertical_outcome",
    "horizon_outcome",
    "touch_offset",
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

PROSPECTIVE_CYCLE4_FIELDS: tuple[str, ...] = (
    "signal",
    "symbol",
    "timeframe",
    "horizon",
    "direction",
    "probability",
    "barriers",
    "triggered_engines",
    "decision_reason",
    "observed_outcome",
    "latency_ms",
    "data_integrity_ok",
)


class CausalMetaLabeler:
    """Meta-modelo linear regularizado para estimar P(sinal primario correto | contexto causal)."""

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
        """Treina exclusivamente em dados do fold de treino, validando ausencia de leakage."""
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
            raise ValueError("Dimensoes inconsistentes para CausalMetaLabeler.fit")

        valid = np.isfinite(p) & ((y == 0.0) | (y == 1.0)) & (p != 0.5)
        self._model = None
        self._fitted = False
        if int(np.sum(valid)) < self.min_samples:
            self._fitted = True
            return self

        Xv = X[valid]
        pv = p[valid]
        yv = y[valid]
        # Rotulo meta: 1 se a direcao prevista pelo modelo primario acertou, 0 caso contrario
        y_meta = (((pv > 0.5) & (yv == 1.0)) | ((pv < 0.5) & (yv == 0.0))).astype(int)
        if len(np.unique(y_meta)) < 2:
            self._fitted = True
            return self

        # Imputacao e padronizacao calculadas EXCLUSIVAMENTE no treino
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
        """Retorna P(sinal primario correto) em [0.001, 0.999]; NaN se nao ajustado."""
        X = np.asarray(meta_features, dtype=float)
        if X.ndim == 1:
            X = X.reshape(1, -1)
        out = np.full(len(X), np.nan, dtype=float)
        if not self._fitted or self._model is None or self._medians is None or self._scales is None:
            return out
        if X.shape[1] != len(self._medians):
            raise ValueError("Numero de features incompativel no CausalMetaLabeler.predict")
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
    horizon: int = 1,
    horizon_has_edge: bool | None = None,
    expected_value: float | None = None,
    excessive_noise: bool = False,
    trend_confirmed: bool = False,
    reversal_confirmed: bool = False,
) -> dict[str, Any]:
    """Classifica candidato a sinal nos 8 estados explicitos + tags de qualidade (fail-closed -> AGUARDAR)."""
    reasons: list[str] = []
    tags: list[str] = []

    if not candle_complete:
        return {
            "state": "CANDLE_INCOMPLETO",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": None,
            "reasons": ["CANDLE_INCOMPLETO"],
            "quality_tags": ["DADOS_INCOMPLETOS"],
            "horizon": int(horizon),
        }

    if int(feed_delay_ms) > int(max_delay_ms):
        return {
            "state": "DADOS_ATRASADOS",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": None,
            "reasons": [f"FEED_DELAY_MS={int(feed_delay_ms)}>{int(max_delay_ms)}"],
            "quality_tags": ["CANDLE_ATRASADO"],
            "horizon": int(horizon),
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
            "quality_tags": ["DADOS_INCOMPLETOS"],
            "horizon": int(horizon),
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
            "quality_tags": ["MERCADO_LATERAL"],
            "horizon": int(horizon),
        }

    # Contradicoes explicitas (falso rompimento ou divergencia forte MTF / Cross-Asset)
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
            "quality_tags": ["DIVERGENCIA_ENTRE_MOTORES"],
            "horizon": int(horizon),
        }

    # Falta de confirmacao ou ruido excessivo
    if excessive_noise:
        reasons.append("EXCESSIVE_NOISE")
        tags.append("RUIDO_EXCESSIVO")
    if meta_label_score is not None and math.isfinite(float(meta_label_score)) and float(meta_label_score) < float(min_meta_score):
        reasons.append(f"META_LABEL_BELOW_{min_meta_score:.2f}")
    if cross_asset_confirmation is not None and math.isfinite(float(cross_asset_confirmation)) and float(cross_asset_confirmation) < -0.5:
        reasons.append("CROSS_ASSET_UNCONFIRMED")
    if not timeframe_guard_allow:
        reasons.append(timeframe_guard_reason or "TIMEFRAME_GUARD_BLOCK")
    if reasons:
        if not tags:
            tags.append("SINAL_FRACO")
        return {
            "state": "MOVIMENTO_SEM_CONFIRMACAO",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": direction,
            "reasons": reasons,
            "quality_tags": tags,
            "horizon": int(horizon),
        }

    # Horizonte sem vantagem ou EV nao positivo (Ciclo 4)
    if horizon_has_edge is False:
        return {
            "state": "OPORTUNIDADE_FRACA",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": direction,
            "reasons": [f"HORIZON_H{int(horizon)}_NO_EDGE"],
            "quality_tags": ["HORIZONTE_SEM_VANTAGEM", "SINAL_FRACO"],
            "horizon": int(horizon),
        }

    if expected_value is not None and not isinstance(expected_value, bool) and math.isfinite(float(expected_value)) and float(expected_value) <= 0.0:
        return {
            "state": "OPORTUNIDADE_FRACA",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": direction,
            "reasons": [f"EV={float(expected_value):.4f}<=0"],
            "quality_tags": ["OPORTUNIDADE_SEM_EV_POSITIVO", "SINAL_FRACO"],
            "horizon": int(horizon),
        }

    if edge < float(min_prob_edge) or direction is None:
        return {
            "state": "OPORTUNIDADE_FRACA",
            "decision": "AGUARDAR",
            "allow": False,
            "direction": direction,
            "reasons": [f"EDGE={edge:.4f}<{float(min_prob_edge):.4f}"],
            "quality_tags": ["SINAL_FRACO"],
            "horizon": int(horizon),
        }

    # Oportunidade valida: classifica forca e contexto
    if edge >= max(0.08, float(min_prob_edge) * 1.4):
        tags.append("SINAL_FORTE")
    else:
        tags.append("SINAL_MODERADO")
    if trend_confirmed or regime_label in ("TREND_LOW_VOL", "TREND_HIGH_VOL"):
        tags.append("TENDENCIA_CONFIRMADA")
    if reversal_confirmed:
        tags.append("REVERSAO_CONFIRMADA")

    return {
        "state": "OPORTUNIDADE_VALIDA",
        "decision": direction,
        "allow": True,
        "direction": direction,
        "reasons": ["ALL_CAUSAL_CHECKS_PASSED"],
        "quality_tags": tags,
        "horizon": int(horizon),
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
    horizon: int = 1,
    barriers: Mapping[str, Any] | None = None,
    decision: str | None = None,
) -> dict[str, Any]:
    """Constroi registro prospectivo `observation_only` (Ciclos 3 e 4 — sem ativar producao)."""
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
    reasons_list = [str(r) for r in decision_reasons]
    state_clean = signal_state if signal_state in SIGNAL_STATES else "DADOS_INSUFICIENTES"
    sig_val = str(decision) if decision is not None else (
        str(predicted_direction) if state_clean == "OPORTUNIDADE_VALIDA" else "AGUARDAR"
    )
    record: dict[str, Any] = {
        "mode": "observation_only",
        "real_order_executed": False,
        "live_collection_enabled": False,
        "signal_state": state_clean,
        "timestamp_ms": int(timestamp_ms),
        "symbol": str(symbol),
        "timeframe": str(timeframe),
        "predicted_direction": str(predicted_direction),
        "calibrated_probability": prob_clean,
        "triggered_engines": [str(e) for e in triggered_engines],
        "decision_reasons": reasons_list,
        "reference_candle": candle_snap,
        "horizon_outcome": None if horizon_outcome is None else str(horizon_outcome),
        "latency_ms": lat_clean,
        "data_integrity_ok": bool(data_integrity_ok),
        # Campos Ciclo 4 (Secao 16)
        "signal": sig_val,
        "horizon": int(horizon),
        "direction": str(predicted_direction),
        "probability": prob_clean,
        "barriers": dict(barriers) if barriers is not None else None,
        "decision_reason": reasons_list[0] if reasons_list else state_clean,
        "observed_outcome": None if horizon_outcome is None else str(horizon_outcome),
    }
    return record
