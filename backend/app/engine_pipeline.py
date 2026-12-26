"""Pipeline integrado e rastreável dos 14 motores do TITAN VISION AI (Ciclos 2 e 3).

Constrói uma análise causal com dependências explícitas (sem votação artificial):
- Volatilidade atua exclusivamente como contexto/filtro quando não fornece evidência direcional.
- Integra Cross-Asset causal, Meta-Labeling, Calibração Estratificada e Seletor de 8 Estados.
- Cada estágio registra sua entrada, saída e motivo em `trace` auditável.
- Erros ou dados inválidos/incompletos nunca são convertidos em sinal positivo (fail-closed -> AGUARDAR).
"""

from __future__ import annotations

import math
from typing import Any, Mapping

import numpy as np

from .hmm import classify_regime_label, forward_regime_matrix
from .microstructure import MICROSTRUCTURE_NAMES, microstructure_matrix
from .mtf_confluence import MTF_CONFLUENCE_NAMES, mtf_confluence_matrix
from .signal_selector import classify_signal_state
from .stratified_calibration import StratifiedPlattCalibrator
from .timeframe_guards import evaluate_timeframe_guard, volatility_context

ENGINE_DEPENDENCY_GRAPH: dict[str, tuple[str, ...]] = {
    "1_trend": ("candles",),
    "2_momentum": ("candles",),
    "3_volatility_context": ("candles",),
    "4_price_action_microstructure": ("candles",),
    "5_support_resistance": ("candles",),
    "6_pattern_recognition": ("4_price_action_microstructure",),
    "7_market_regime_hmm": ("candles", "3_volatility_context"),
    "8_ai_prediction": (
        "1_trend", "2_momentum", "3_volatility_context",
        "4_price_action_microstructure", "5_support_resistance",
        "6_pattern_recognition", "7_market_regime_hmm", "cross_asset_context",
    ),
    "9_meta_label": ("8_ai_prediction", "7_market_regime_hmm", "4_price_action_microstructure", "cross_asset_context"),
    "10_probability_calibration": ("8_ai_prediction", "7_market_regime_hmm"),
    "11_consensus_mtf": ("1_trend", "10_probability_calibration", "cross_asset_context"),
    "12_risk_filter": ("3_volatility_context", "7_market_regime_hmm", "9_meta_label", "11_consensus_mtf"),
    "13_loss_analyzer": ("recorded_observations",),
    "14_timeframe_guard": ("candles", "3_volatility_context", "12_risk_filter"),
}


def evaluate_integrated_engines(
    *,
    timeframe: str,
    open_time_ms: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    ai_prob_up: float | None,
    hmm_params: dict[str, Any] | None = None,
    meta_label_score: float | None = None,
    min_prob_edge: float = 0.0556,
    m1_context: dict[str, np.ndarray] | None = None,
    bar_ms: int = 60_000,
    candle_complete: bool = True,
    feed_delay_ms: int = 0,
    cross_asset_info: Mapping[str, float | None] | None = None,
    stratified_calibrator: StratifiedPlattCalibrator | None = None,
    stratum_key: str | None = None,
    max_delay_ms: int = 10_000,
    horizon: int = 1,
    barriers: Mapping[str, Any] | None = None,
    horizon_has_edge: bool | None = None,
    expected_value: float | None = None,
) -> dict[str, Any]:
    """Executa avaliação integrada dos 14 motores com trilha explícita e fail-closed."""
    trace: dict[str, Any] = {
        "timeframe": timeframe,
        "horizon": int(horizon),
        "barriers": dict(barriers) if barriers is not None else None,
        "dependencies": ENGINE_DEPENDENCY_GRAPH,
        "stages": {},
    }

    # Fail-closed em candle incompleto, atraso severo ou probabilidade inválida
    if not candle_complete:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "CANDLE_INCOMPLETE",
            "signal_state": "CANDLE_INCOMPLETO",
            "trace": trace,
        }
    if int(feed_delay_ms) > int(max_delay_ms):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "FEED_DELAY_EXCEEDED",
            "signal_state": "DADOS_ATRASADOS",
            "trace": trace,
        }
    if ai_prob_up is None or isinstance(ai_prob_up, bool) or not math.isfinite(float(ai_prob_up)):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INVALID_AI_PROBABILITY",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    raw_prob = float(ai_prob_up)
    if raw_prob < 0.0 or raw_prob > 1.0:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "PROBABILITY_OUT_OF_RANGE",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    if isinstance(meta_label_score, bool):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INVALID_META_LABEL_SCORE",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    if len(open_time_ms) == 0:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INSUFFICIENT_CANDLES",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    if len(open_time_ms) > 1 and bool(np.any(np.diff(open_time_ms) <= 0)):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "OUT_OF_ORDER_CANDLES",
            "signal_state": "DADOS_FORA_DE_SEQUENCIA",
            "trace": trace,
        }

    bars = [
        {
            "open_time_ms": int(open_time_ms[i]),
            "open": float(open_[i]),
            "high": float(high[i]),
            "low": float(low[i]),
            "close": float(close[i]),
            "complete": bool(candle_complete) if i == len(open_time_ms) - 1 else True,
            "integrity_ok": True,
        }
        for i in range(len(open_time_ms))
    ]

    # 3. Contexto de volatilidade (exclusivamente contexto/filtro, nunca voto direcional)
    vol = volatility_context(bars)
    trace["stages"]["3_volatility_context"] = vol

    # 4 & 6. Microestrutura / Price Action / Padrões
    micro = microstructure_matrix(open_time_ms, open_, high, low, close, bar_ms=bar_ms)
    last_micro = {
        name: (None if not np.isfinite(micro[-1, idx]) else round(float(micro[-1, idx]), 6))
        for idx, name in enumerate(MICROSTRUCTURE_NAMES)
    } if len(micro) else {}
    trace["stages"]["4_price_action_microstructure"] = last_micro

    # 7. Regime de mercado (HMM forward-only)
    regime_label = "UNKNOWN"
    regime_info: dict[str, Any] = {"regime_label": regime_label}
    if hmm_params is not None and len(close) >= 2:
        reg = forward_regime_matrix(open_time_ms, close, hmm_params, bar_ms=bar_ms)
        hv_p = float(reg[-1, 0]) if np.isfinite(reg[-1, 0]) else float("nan")
        eff = float(reg[-1, 2]) if np.isfinite(reg[-1, 2]) else float("nan")
        regime_label = classify_regime_label(hv_p, eff)
        regime_info = {
            "hmm_high_vol_prob": None if not math.isfinite(hv_p) else round(hv_p, 4),
            "regime_trend_efficiency": None if not math.isfinite(eff) else round(eff, 4),
            "regime_label": regime_label,
        }
    trace["stages"]["7_market_regime_hmm"] = regime_info

    # 10. Calibração estratificada (opcional, ajustada exclusivamente no treino)
    prob = raw_prob
    if stratified_calibrator is not None:
        key = stratum_key if stratum_key is not None else f"{timeframe}|{regime_label}"
        cal_arr = stratified_calibrator.predict(np.array([raw_prob], dtype=float), strata=[key])
        if len(cal_arr) == 1 and np.isfinite(cal_arr[0]):
            prob = float(cal_arr[0])

    # 11. Confluência MTF causal (se histórico M1 fornecido) + contexto Cross-Asset
    mtf_info: dict[str, Any] = {}
    if m1_context is not None:
        mtf_mat = mtf_confluence_matrix(
            m1_context["open_time_ms"],
            m1_context["open"],
            m1_context["high"],
            m1_context["low"],
            m1_context["close"],
            target_open_time_ms=open_time_ms,
            target_close=close,
            target_bar_ms=bar_ms,
        )
        if len(mtf_mat):
            mtf_info = {
                name: (None if not np.isfinite(mtf_mat[-1, idx]) else round(float(mtf_mat[-1, idx]), 6))
                for idx, name in enumerate(MTF_CONFLUENCE_NAMES)
            }
    trace["stages"]["11_consensus_mtf"] = mtf_info
    ca_clean = {
        str(k): (None if v is None or not math.isfinite(float(v)) else round(float(v), 6))
        for k, v in (cross_asset_info or {}).items()
    }
    trace["stages"]["cross_asset_context"] = ca_clean

    # Direção proposta pela probabilidade calibrada (exige margem mínima acima de 0.50)
    edge = abs(prob - 0.5)
    if edge < float(min_prob_edge):
        trace["stages"]["10_probability_calibration"] = {"prob_up": round(prob, 4), "raw_prob_up": round(raw_prob, 4), "edge": round(edge, 4), "passed": False}
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INSUFFICIENT_CALIBRATED_EDGE",
            "signal_state": "OPORTUNIDADE_FRACA",
            "trace": trace,
        }

    direction = "COMPRA" if prob > 0.5 else "VENDA"
    trace["stages"]["10_probability_calibration"] = {"prob_up": round(prob, 4), "raw_prob_up": round(raw_prob, 4), "edge": round(edge, 4), "direction": direction, "passed": True}

    # 9 & 12. Filtro de Meta-Label e Risco (falso rompimento / volatilidade / divergência MTF / Cross-Asset)
    if meta_label_score is not None and math.isfinite(float(meta_label_score)) and float(meta_label_score) < 0.55:
        trace["stages"]["9_meta_label"] = {"score": round(float(meta_label_score), 4), "passed": False}
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "META_LABEL_VETO",
            "signal_state": "MOVIMENTO_SEM_CONFIRMACAO",
            "trace": trace,
        }
    if meta_label_score is not None and math.isfinite(float(meta_label_score)):
        trace["stages"]["9_meta_label"] = {"score": round(float(meta_label_score), 4), "passed": True}

    if direction == "COMPRA" and last_micro.get("false_breakout_up") == 1.0:
        return {"decision": "AGUARDAR", "allow": False, "reason": "FALSE_BREAKOUT_UP_VETO", "signal_state": "SINAL_CONTRADITORIO", "trace": trace}
    if direction == "VENDA" and last_micro.get("false_breakout_down") == 1.0:
        return {"decision": "AGUARDAR", "allow": False, "reason": "FALSE_BREAKOUT_DOWN_VETO", "signal_state": "SINAL_CONTRADITORIO", "trace": trace}

    mtf_conf = mtf_info.get("mtf_confluence_score")
    if mtf_conf is not None:
        if (direction == "COMPRA" and mtf_conf < -0.25) or (direction == "VENDA" and mtf_conf > 0.25):
            return {"decision": "AGUARDAR", "allow": False, "reason": "MTF_DIVERGENCE_VETO", "signal_state": "SINAL_CONTRADITORIO", "trace": trace}

    ca_div = ca_clean.get("ca_divergence_score")
    if ca_div is not None and ca_div >= 2.5:
        return {"decision": "AGUARDAR", "allow": False, "reason": "CROSS_ASSET_DIVERGENCE_VETO", "signal_state": "SINAL_CONTRADITORIO", "trace": trace}

    # 14. Timeframe Guard (M1 / M5 / M15)
    now_ms = (int(open_time_ms[-1]) + int(bar_ms) + int(feed_delay_ms)) if len(open_time_ms) else None
    guard = evaluate_timeframe_guard(
        timeframe=timeframe,
        direction=direction,
        bars=bars,
        now_ms=now_ms,
    )
    trace["stages"]["14_timeframe_guard"] = guard
    if not guard.get("allow", False):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": str(guard.get("reason") or "TIMEFRAME_GUARD_VETO"),
            "signal_state": "MOVIMENTO_SEM_CONFIRMACAO",
            "trace": trace,
        }

    # Classificador final dos 8 estados
    selector = classify_signal_state(
        prob_up=prob,
        candle_complete=candle_complete,
        feed_delay_ms=feed_delay_ms,
        max_delay_ms=max_delay_ms,
        bars_available=len(open_time_ms),
        min_bars_required=1,
        regime_label=regime_label,
        min_prob_edge=min_prob_edge,
        mtf_confluence_score=mtf_conf,
        cross_asset_confirmation=ca_clean.get("ca_group_confirmation"),
        cross_asset_divergence=ca_div,
        false_breakout_up=last_micro.get("false_breakout_up"),
        false_breakout_down=last_micro.get("false_breakout_down"),
        meta_label_score=meta_label_score,
        min_meta_score=0.55,
        timeframe_guard_allow=bool(guard.get("allow", False)),
        timeframe_guard_reason=str(guard.get("reason") or ""),
        horizon=int(horizon),
        horizon_has_edge=horizon_has_edge,
        expected_value=expected_value,
    )
    trace["stages"]["signal_selector"] = selector
    if not selector["allow"]:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": selector["reasons"][0] if selector["reasons"] else selector["state"],
            "signal_state": selector["state"],
            "regime": regime_label,
            "trace": trace,
        }

    return {
        "decision": direction,
        "allow": True,
        "reason": "INTEGRATED_PIPELINE_OK",
        "signal_state": "OPORTUNIDADE_VALIDA",
        "regime": regime_label,
        "prob_up": round(prob, 6),
        "trace": trace,
    }

CYCLE17_ABSTENTION_TRIGGERS: tuple[str, ...] = (
    "LOW_CONFIDENCE",
    "POOR_CALIBRATION",
    "INSUFFICIENT_DATA",
    "DELAYED_FEED",
    "ENGINE_DIVERGENCE",
    "UNFAVORABLE_REGIME",
    "NO_STATISTICAL_EDGE",
)


def evaluate_smart_abstention(
    *,
    prob_up: float | None,
    bars_available: int,
    min_bars_required: int = 30,
    candles_valid: bool = True,
    candle_complete: bool = True,
    feed_delay_ms: int = 0,
    max_delay_ms: int = 10_000,
    min_prob_edge: float = 0.0556,
    confidence: float | None = None,
    min_confidence: float = 0.0,
    calibration_brier: float | None = None,
    calibration_ece: float | None = None,
    max_brier: float = 0.25,
    max_ece: float = 0.05,
    pipeline_result: Mapping[str, Any] | None = None,
    regime_label: str | None = None,
    expected_value: float | None = None,
    horizon_has_edge: bool | None = None,
) -> dict[str, Any]:
    """Avalia os 7 bloqueios inteligentes do Ciclo 17 (fail-closed -> AGUARDAR)."""
    triggers: list[str] = []

    # 1. INSUFFICIENT_DATA
    prob_valid = (
        prob_up is not None
        and not isinstance(prob_up, bool)
        and math.isfinite(float(prob_up))
        and 0.0 <= float(prob_up) <= 1.0
    )
    if (
        not candles_valid
        or not candle_complete
        or int(bars_available) < int(min_bars_required)
        or not prob_valid
    ):
        triggers.append("INSUFFICIENT_DATA")

    # 2. DELAYED_FEED
    if isinstance(feed_delay_ms, bool) or int(feed_delay_ms) > int(max_delay_ms) or int(feed_delay_ms) < -5_000:
        triggers.append("DELAYED_FEED")

    # 3. POOR_CALIBRATION
    if (
        (calibration_brier is not None and not isinstance(calibration_brier, bool) and math.isfinite(float(calibration_brier)) and float(calibration_brier) >= float(max_brier))
        or (calibration_ece is not None and not isinstance(calibration_ece, bool) and math.isfinite(float(calibration_ece)) and float(calibration_ece) > float(max_ece))
    ):
        triggers.append("POOR_CALIBRATION")

    # 4. LOW_CONFIDENCE
    if prob_valid:
        edge = abs(float(prob_up) - 0.5)
        if edge < float(min_prob_edge):
            triggers.append("LOW_CONFIDENCE")
    if (
        confidence is not None
        and not isinstance(confidence, bool)
        and math.isfinite(float(confidence))
        and float(confidence) < float(min_confidence)
        and "LOW_CONFIDENCE" not in triggers
    ):
        triggers.append("LOW_CONFIDENCE")

    # 5. ENGINE_DIVERGENCE
    pipe_reason = str((pipeline_result or {}).get("reason") or "")
    pipe_state = str((pipeline_result or {}).get("signal_state") or "")
    if (
        pipe_reason in (
            "MTF_DIVERGENCE_VETO",
            "CROSS_ASSET_DIVERGENCE_VETO",
            "FALSE_BREAKOUT_UP_VETO",
            "FALSE_BREAKOUT_DOWN_VETO",
        )
        or pipe_state == "SINAL_CONTRADITORIO"
    ):
        triggers.append("ENGINE_DIVERGENCE")

    # 6. UNFAVORABLE_REGIME
    reg = str(regime_label or (pipeline_result or {}).get("regime") or "").upper()
    if (
        pipe_reason in ("VOLATILITY_SPIKE_BLOCK", "TIMEFRAME_GUARD_BLOCK", "TIMEFRAME_GUARD_VETO")
        or reg in ("EXTREME_VOL", "UNFAVORABLE", "SIDEWAYS_NO_EDGE", "HIGH_VOL_CHOP")
    ):
        triggers.append("UNFAVORABLE_REGIME")

    # 7. NO_STATISTICAL_EDGE
    if (
        (expected_value is not None and not isinstance(expected_value, bool) and math.isfinite(float(expected_value)) and float(expected_value) <= 0.0)
        or horizon_has_edge is False
        or pipe_reason in ("NEGATIVE_EXPECTED_VALUE", "HORIZON_WITHOUT_EDGE")
    ):
        triggers.append("NO_STATISTICAL_EDGE")

    should_abstain = len(triggers) > 0
    direction = "AGUARDAR"
    if not should_abstain and prob_valid:
        direction = "COMPRA" if float(prob_up) > 0.5 else "VENDA"

    return {
        "should_abstain": should_abstain,
        "decision": direction,
        "triggers": triggers,
        "primary_trigger": triggers[0] if triggers else None,
        "evaluated_triggers": list(CYCLE17_ABSTENTION_TRIGGERS),
    }


run_14_engine_pipeline = evaluate_integrated_engines
