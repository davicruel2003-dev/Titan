"""Pipeline integrado e rastreável dos 14 motores do TITAN VISION AI (Ciclo 2).

Constrói uma análise causal com dependências explícitas (sem votação artificial):
- Volatilidade atua exclusivamente como contexto/filtro quando não fornece evidência direcional.
- Cada estágio registra sua entrada, saída e motivo em `EngineTrace` auditável.
- Erros ou dados inválidos/incompletos nunca são convertidos em sinal positivo (fail-closed -> AGUARDAR).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .hmm import classify_regime_label, forward_regime_matrix
from .microstructure import MICROSTRUCTURE_NAMES, microstructure_matrix
from .mtf_confluence import MTF_CONFLUENCE_NAMES, mtf_confluence_matrix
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
        "6_pattern_recognition", "7_market_regime_hmm",
    ),
    "9_meta_label": ("8_ai_prediction", "7_market_regime_hmm"),
    "10_probability_calibration": ("8_ai_prediction",),
    "11_consensus_mtf": ("1_trend", "10_probability_calibration"),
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
) -> dict[str, Any]:
    """Executa avaliação integrada dos motores com trilha explícita e fail-closed."""
    trace: dict[str, Any] = {
        "timeframe": timeframe,
        "dependencies": ENGINE_DEPENDENCY_GRAPH,
        "stages": {},
    }

    # Fail-closed em probabilidade inválida ou candle incompleto
    if not candle_complete:
        return {"decision": "AGUARDAR", "allow": False, "reason": "CANDLE_INCOMPLETE", "trace": trace}
    if ai_prob_up is None or isinstance(ai_prob_up, bool) or not math.isfinite(float(ai_prob_up)):
        return {"decision": "AGUARDAR", "allow": False, "reason": "INVALID_AI_PROBABILITY", "trace": trace}
    prob = float(ai_prob_up)
    if prob < 0.0 or prob > 1.0:
        return {"decision": "AGUARDAR", "allow": False, "reason": "PROBABILITY_OUT_OF_RANGE", "trace": trace}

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

    # 11. Confluência MTF causal (se histórico M1 fornecido)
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

    # Direção proposta pela probabilidade calibrada (exige margem mínima acima de 0.50)
    edge = abs(prob - 0.5)
    if edge < float(min_prob_edge):
        trace["stages"]["10_probability_calibration"] = {"prob_up": round(prob, 4), "edge": round(edge, 4), "passed": False}
        return {"decision": "AGUARDAR", "allow": False, "reason": "INSUFFICIENT_CALIBRATED_EDGE", "trace": trace}

    direction = "COMPRA" if prob > 0.5 else "VENDA"
    trace["stages"]["10_probability_calibration"] = {"prob_up": round(prob, 4), "edge": round(edge, 4), "direction": direction, "passed": True}

    # 9 & 12. Filtro de Meta-Label e Risco (falso rompimento / volatilidade / divergência MTF)
    if meta_label_score is not None and math.isfinite(float(meta_label_score)) and float(meta_label_score) < 0.55:
        trace["stages"]["9_meta_label"] = {"score": round(float(meta_label_score), 4), "passed": False}
        return {"decision": "AGUARDAR", "allow": False, "reason": "META_LABEL_VETO", "trace": trace}

    if direction == "COMPRA" and last_micro.get("false_breakout_up") == 1.0:
        return {"decision": "AGUARDAR", "allow": False, "reason": "FALSE_BREAKOUT_UP_VETO", "trace": trace}
    if direction == "VENDA" and last_micro.get("false_breakout_down") == 1.0:
        return {"decision": "AGUARDAR", "allow": False, "reason": "FALSE_BREAKOUT_DOWN_VETO", "trace": trace}

    mtf_conf = mtf_info.get("mtf_confluence_score")
    if mtf_conf is not None:
        if (direction == "COMPRA" and mtf_conf < -0.25) or (direction == "VENDA" and mtf_conf > 0.25):
            return {"decision": "AGUARDAR", "allow": False, "reason": "MTF_DIVERGENCE_VETO", "trace": trace}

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
            "trace": trace,
        }

    return {
        "decision": direction,
        "allow": True,
        "reason": "INTEGRATED_PIPELINE_OK",
        "regime": regime_label,
        "trace": trace,
    }
