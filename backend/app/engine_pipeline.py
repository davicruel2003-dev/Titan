"""Pipeline integrado e rastreável dos 14 motores do TITAN VISION AI (Ciclos 2 e 3).

Constrói uma análise causal com dependências explícitas (sem votação artificial):
- Volatilidade atua exclusivamente como contexto/filtro quando não fornece evidência direcional.
- Integra Cross-Asset causal, Meta-Labeling, Calibração Estratificada e Seletor de 8 Estados.
- Cada estágio registra sua entrada, saída e motivo em `trace` auditável.
- Erros ou dados inválidos/incompletos nunca são convertidos em sinal positivo (fail-closed -> AGUARDAR).
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np

from .hmm import classify_regime_label, fit_hmm, forward_regime_matrix
from .microstructure import MICROSTRUCTURE_NAMES, microstructure_matrix
from .mtf_confluence import MTF_CONFLUENCE_NAMES, mtf_confluence_matrix
from .signal_selector import classify_signal_state
from .settlement_sync_audit import CandleSyncGuard, TIMEFRAME_INTERVAL_MS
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



def _parse_finite_float(value: Any) -> tuple[bool, float | None]:
    """Converte estritamente para float finito rejeitando None, bool, strings inválidas, NaN e Inf."""
    if value is None or isinstance(value, bool):
        return False, None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False, None
    if not math.isfinite(num):
        return False, None
    return True, num


def _parse_strict_int(value: Any) -> tuple[bool, int | None]:
    """Converte estritamente para int rejeitando None, bool, strings inválidas, NaN, Inf e fracionários."""
    if value is None or isinstance(value, bool):
        return False, None
    if isinstance(value, (int, np.integer)):
        return True, int(value)
    ok, num = _parse_finite_float(value)
    if not ok or num is None or not num.is_integer():
        return False, None
    return True, int(num)


def compute_directional_probability_and_ev80(
    *,
    p_up: Any,
    p_down: Any = None,
    direction: Any = None,
    payout: float = 0.80,
) -> dict[str, Any]:
    """Valida coerência entre p_up, p_down e direção, retornando probabilidade direcional e EV80 exato."""
    ok_payout, pay_val = _parse_finite_float(payout)
    if not ok_payout or pay_val is None or pay_val <= 0.0:
        return {
            "valid": False,
            "error": "INVALID_PAYOUT",
            "p_up": None,
            "p_down": None,
            "directional_probability": None,
            "direction": "AGUARDAR",
            "ev80": None,
        }

    ok_up, up_val = _parse_finite_float(p_up) if p_up is not None else (False, None)
    ok_down, down_val = _parse_finite_float(p_down) if p_down is not None else (False, None)

    if p_up is not None and (not ok_up or up_val is None or not (0.0 <= up_val <= 1.0)):
        return {
            "valid": False,
            "error": "INVALID_P_UP",
            "p_up": None,
            "p_down": None,
            "directional_probability": None,
            "direction": "AGUARDAR",
            "ev80": None,
        }
    if p_down is not None and (not ok_down or down_val is None or not (0.0 <= down_val <= 1.0)):
        return {
            "valid": False,
            "error": "INVALID_P_DOWN",
            "p_up": None,
            "p_down": None,
            "directional_probability": None,
            "direction": "AGUARDAR",
            "ev80": None,
        }
    if up_val is None and down_val is None:
        return {
            "valid": False,
            "error": "MISSING_PROBABILITIES",
            "p_up": None,
            "p_down": None,
            "directional_probability": None,
            "direction": "AGUARDAR",
            "ev80": None,
        }
    if up_val is not None and down_val is not None:
        if abs((up_val + down_val) - 1.0) > 1e-3:
            return {
                "valid": False,
                "error": "CONTRADICTORY_PROBABILITIES",
                "p_up": up_val,
                "p_down": down_val,
                "directional_probability": None,
                "direction": "AGUARDAR",
                "ev80": None,
            }
    elif up_val is not None:
        down_val = 1.0 - up_val
    else:
        up_val = 1.0 - float(down_val)

    dir_norm: str | None = None
    if direction is not None:
        if isinstance(direction, bool) or not isinstance(direction, str):
            return {
                "valid": False,
                "error": "INVALID_DIRECTION",
                "p_up": up_val,
                "p_down": down_val,
                "directional_probability": None,
                "direction": "AGUARDAR",
                "ev80": None,
            }
        dir_norm = direction.strip().upper()
        if dir_norm not in ("COMPRA", "VENDA", "AGUARDAR"):
            return {
                "valid": False,
                "error": "INVALID_DIRECTION",
                "p_up": up_val,
                "p_down": down_val,
                "directional_probability": None,
                "direction": "AGUARDAR",
                "ev80": None,
            }

    if dir_norm == "COMPRA":
        if up_val < 0.5 and down_val > 0.5:
            return {
                "valid": False,
                "error": "CONTRADICTORY_DIRECTION_PROBABILITY",
                "p_up": up_val,
                "p_down": down_val,
                "directional_probability": None,
                "direction": "AGUARDAR",
                "ev80": None,
            }
        p_dir = up_val
        resolved_dir = "COMPRA"
    elif dir_norm == "VENDA":
        if down_val < 0.5 and up_val > 0.5:
            return {
                "valid": False,
                "error": "CONTRADICTORY_DIRECTION_PROBABILITY",
                "p_up": up_val,
                "p_down": down_val,
                "directional_probability": None,
                "direction": "AGUARDAR",
                "ev80": None,
            }
        p_dir = down_val
        resolved_dir = "VENDA"
    else:
        if up_val > 0.5:
            resolved_dir = "COMPRA"
            p_dir = up_val
        elif down_val > 0.5:
            resolved_dir = "VENDA"
            p_dir = down_val
        else:
            resolved_dir = "AGUARDAR"
            p_dir = 0.5

    ev80 = round(pay_val * p_dir - (1.0 - p_dir), 6)
    return {
        "valid": True,
        "error": None,
        "p_up": round(up_val, 6),
        "p_down": round(down_val, 6),
        "directional_probability": round(p_dir, 6),
        "direction": resolved_dir,
        "ev80": ev80,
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
    sync_guard_result: Mapping[str, Any] | None = None,
    experimental_engines_enabled: bool = False,
    loss_risk_context: Mapping[str, Any] | None = None,
    decided_at_ms: int | None = None,
    due_at_ms: int | None = None,
) -> dict[str, Any]:
    """Executa avaliação integrada dos 14 motores com trilha explícita e fail-closed."""
    ok_horizon, horizon_int = _parse_strict_int(horizon)
    trace: dict[str, Any] = {
        "timeframe": timeframe,
        "horizon": horizon_int if ok_horizon else None,
        "barriers": dict(barriers) if isinstance(barriers, Mapping) else None,
        "dependencies": ENGINE_DEPENDENCY_GRAPH,
        "stages": {},
    }

    if not ok_horizon or horizon_int is None or horizon_int < 1:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INVALID_HORIZON",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }

    # Ciclo 53: integração fail-closed do CandleSyncGuard no pipeline de motores
    if sync_guard_result is not None:
        sync_dict = dict(sync_guard_result)
        trace["stages"]["candle_sync_guard"] = sync_dict
        sync_ok = (sync_dict.get("valid", True) is True) and (sync_dict.get("accepted", True) is True)
        if not sync_ok:
            s_reason = str(sync_dict.get("reason") or "SYNC_BLOCKED")
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": f"SYNC_GUARD_{s_reason}",
                "signal_state": "CANDLE_INCOMPLETO" if "INCOMPLETE" in s_reason else "DADOS_ATRASADOS",
                "trace": trace,
            }
    elif decided_at_ms is not None and len(open_time_ms) > 0:
        tf_norm = str(timeframe or "").strip().lower()
        tf_key = {"m1": "1m", "m5": "5m", "m15": "15m"}.get(tf_norm, tf_norm)
        if tf_key in TIMEFRAME_INTERVAL_MS:
            iv_ms = TIMEFRAME_INTERVAL_MS[tf_key]
            c_open = int(open_time_ms[-1])
            exp_due = int(due_at_ms) if due_at_ms is not None else (c_open + iv_ms + horizon_int * iv_ms)
            sg_check = CandleSyncGuard().validate_entry_and_expiry(
                timeframe=tf_key,
                candle_open_ms=c_open,
                decided_at_ms=int(decided_at_ms),
                due_at_ms=exp_due,
                horizon=horizon_int,
                candle_closed=bool(candle_complete),
            )
            trace["stages"]["candle_sync_guard"] = sg_check
            if not sg_check.get("valid", False):
                s_reason = str(sg_check.get("reason") or "SYNC_BLOCKED")
                return {
                    "decision": "AGUARDAR",
                    "allow": False,
                    "reason": f"SYNC_GUARD_{s_reason}",
                    "signal_state": "CANDLE_INCOMPLETO" if "INCOMPLETE" in s_reason else "DADOS_ATRASADOS",
                    "trace": trace,
                }

    # Fail-closed em candle incompleto, atraso negativo/inválido/severo ou probabilidade inválida
    if candle_complete is not True:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "CANDLE_INCOMPLETE",
            "signal_state": "CANDLE_INCOMPLETO",
            "trace": trace,
        }
    ok_delay, delay_val = _parse_finite_float(feed_delay_ms)
    ok_max_delay, max_delay_val = _parse_finite_float(max_delay_ms)
    if not ok_delay or delay_val is None or not ok_max_delay or max_delay_val is None or max_delay_val < 0.0:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INVALID_FEED_DELAY",
            "signal_state": "DADOS_ATRASADOS",
            "trace": trace,
        }
    if delay_val < 0.0 or delay_val > max_delay_val:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "FEED_DELAY_EXCEEDED" if delay_val > max_delay_val else "NEGATIVE_FEED_DELAY",
            "signal_state": "DADOS_ATRASADOS",
            "trace": trace,
        }
    ok_prob, raw_prob_opt = _parse_finite_float(ai_prob_up)
    if not ok_prob or raw_prob_opt is None:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INVALID_AI_PROBABILITY",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    raw_prob = float(raw_prob_opt)
    if raw_prob < 0.0 or raw_prob > 1.0:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "PROBABILITY_OUT_OF_RANGE",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    if meta_label_score is not None:
        ok_meta, meta_val = _parse_finite_float(meta_label_score)
        if not ok_meta or meta_val is None or not (0.0 <= meta_val <= 1.0):
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": "INVALID_META_LABEL_SCORE",
                "signal_state": "DADOS_INSUFICIENTES",
                "trace": trace,
            }
        meta_label_score = meta_val
    if expected_value is not None:
        ok_ev, ev_val = _parse_finite_float(expected_value)
        if not ok_ev or ev_val is None:
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": "INVALID_EXPECTED_VALUE",
                "signal_state": "DADOS_INSUFICIENTES",
                "trace": trace,
            }
        expected_value = ev_val

    try:
        ts_arr = np.asarray(open_time_ms)
        o_arr = np.asarray(open_, dtype=float)
        h_arr = np.asarray(high, dtype=float)
        l_arr = np.asarray(low, dtype=float)
        c_arr = np.asarray(close, dtype=float)
    except (TypeError, ValueError):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INVALID_CANDLE_ARRAYS",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    if ts_arr.dtype == bool or len(ts_arr) == 0:
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INSUFFICIENT_CANDLES",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    if not (len(ts_arr) == len(o_arr) == len(h_arr) == len(l_arr) == len(c_arr)):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "MISMATCHED_CANDLE_LENGTHS",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    try:
        ts_float = ts_arr.astype(float)
    except (TypeError, ValueError):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INVALID_TIMESTAMPS",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    if not bool(np.all(np.isfinite(ts_float))) or bool(np.any(ts_float < 0)):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INVALID_TIMESTAMPS",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    open_time_ms = ts_float.astype(np.int64)
    open_, high, low, close = o_arr, h_arr, l_arr, c_arr
    if len(open_time_ms) > 1 and bool(np.any(np.diff(open_time_ms) <= 0)):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "OUT_OF_ORDER_CANDLES",
            "signal_state": "DADOS_FORA_DE_SEQUENCIA",
            "trace": trace,
        }
    if not (
        bool(np.all(np.isfinite(open_)))
        and bool(np.all(np.isfinite(high)))
        and bool(np.all(np.isfinite(low)))
        and bool(np.all(np.isfinite(close)))
        and bool(np.all(open_ > 0.0))
        and bool(np.all(high > 0.0))
        and bool(np.all(low > 0.0))
        and bool(np.all(close > 0.0))
    ):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "NON_FINITE_OR_NON_POSITIVE_OHLC",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    if bool(np.any(high < np.maximum(open_, close))) or bool(np.any(low > np.minimum(open_, close))):
        return {
            "decision": "AGUARDAR",
            "allow": False,
            "reason": "INVALID_OHLC_GEOMETRY",
            "signal_state": "DADOS_INSUFICIENTES",
            "trace": trace,
        }
    horizon = horizon_int
    feed_delay_ms = int(delay_val)
    max_delay_ms = int(max_delay_val)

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

    # 7. Regime de mercado (HMM forward-only, causal em candles fechados)
    regime_label = "UNKNOWN"
    eff_hmm_params = hmm_params
    hmm_experimental = False
    if eff_hmm_params is None and experimental_engines_enabled and len(close) >= 31:
        eff_hmm_params = compute_experimental_hmm_params(close)
        hmm_experimental = eff_hmm_params is not None
    regime_info: dict[str, Any] = {
        "regime_label": regime_label,
        "experimental": hmm_experimental,
        "auto_approved": False,
    }
    if eff_hmm_params is not None and len(close) >= 2:
        try:
            reg = forward_regime_matrix(open_time_ms, close, eff_hmm_params, bar_ms=bar_ms)
            hv_p = float(reg[-1, 0]) if np.isfinite(reg[-1, 0]) else float("nan")
            eff = float(reg[-1, 2]) if np.isfinite(reg[-1, 2]) else float("nan")
            regime_label = classify_regime_label(hv_p, eff)
            regime_info = {
                "hmm_high_vol_prob": None if not math.isfinite(hv_p) else round(hv_p, 4),
                "regime_trend_efficiency": None if not math.isfinite(eff) else round(eff, 4),
                "regime_label": regime_label,
                "experimental": hmm_experimental,
                "auto_approved": False,
            }
        except Exception:
            trace["stages"]["7_market_regime_hmm"] = {
                "regime_label": "UNKNOWN",
                "error": "HMM_RUNTIME_FAIL_CLOSED",
                "experimental": True,
                "auto_approved": False,
            }
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": "HMM_ENGINE_ERROR",
                "signal_state": "DADOS_INSUFICIENTES",
                "trace": trace,
            }
    trace["stages"]["7_market_regime_hmm"] = regime_info

    # 13. Contexto causal ex-ante de perdas (Ciclo 62/67 — somente observações já liquidadas)
    if loss_risk_context is not None:
        if not isinstance(loss_risk_context, Mapping) or loss_risk_context.get("causal_ex_ante") is False:
            trace["stages"]["13_loss_analyzer"] = {
                "valid": False,
                "reason": "NON_CAUSAL_OR_INVALID_LOSS_CONTEXT",
                "experimental": True,
                "auto_approved": False,
            }
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": "LOSS_RISK_CONTEXT_INVALID",
                "signal_state": "DADOS_INSUFICIENTES",
                "trace": trace,
            }
        trace["stages"]["13_loss_analyzer"] = {
            "causal_ex_ante": True,
            "experimental": True,
            "auto_approved": False,
            "prior_settled_count": int(loss_risk_context.get("prior_settled_count") or 0),
            "recent_loss_rate": loss_risk_context.get("recent_loss_rate"),
            "dominant_loss_category": loss_risk_context.get("dominant_loss_category"),
            "block": bool(loss_risk_context.get("block", False)),
            "reason": str(loss_risk_context.get("reason") or "OK"),
        }
        if bool(loss_risk_context.get("block", False)):
            return {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": str(loss_risk_context.get("reason") or "EX_ANTE_LOSS_CLUSTER_VETO"),
                "signal_state": "REGIME_DESFAVORAVEL",
                "trace": trace,
            }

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

    trace["stages"]["12_risk_filter"] = {
        "passed": True,
        "false_breakout_up": last_micro.get("false_breakout_up"),
        "false_breakout_down": last_micro.get("false_breakout_down"),
        "mtf_confluence_score": mtf_conf,
        "ca_divergence_score": ca_div,
    }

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
    prob_down: float | None = None,
    direction: str | None = None,
    require_calibration: bool = False,
    regime_uncertain: bool = False,
    model_uncertainty: float | None = None,
    max_model_uncertainty: float = 0.25,
    engine_divergence_score: float | None = None,
    max_engine_divergence: float = 0.30,
    volatility_instability: bool = False,
    coverage_ratio: float | None = None,
    min_coverage_ratio: float = 0.02,
    sync_guard_result: Mapping[str, Any] | None = None,
    experimental_engines_enabled: bool = False,
    loss_risk_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Avalia os 7 bloqueios inteligentes dos Ciclos 17 e 20 (fail-closed -> AGUARDAR, sem exceções)."""
    triggers: list[str] = []
    invalid_inputs: list[str] = []

    def _add_trigger(name: str) -> None:
        if name not in triggers:
            triggers.append(name)

    # 1. Validação estrita de probabilidades direcionais (p_up / p_down / direction) e EV80
    prob_info = compute_directional_probability_and_ev80(
        p_up=prob_up,
        p_down=prob_down,
        direction=direction,
        payout=0.80,
    )
    prob_valid = bool(prob_info["valid"])
    if not prob_valid:
        invalid_inputs.append(str(prob_info["error"] or "INVALID_PROBABILITY"))

    # 1b. INSUFFICIENT_DATA
    ok_bars, bars_int = _parse_strict_int(bars_available)
    ok_min_bars, min_bars_int = _parse_strict_int(min_bars_required)
    if not ok_bars or bars_int is None or bars_int < 0:
        invalid_inputs.append("INVALID_BARS_AVAILABLE")
    if not ok_min_bars or min_bars_int is None or min_bars_int < 0:
        invalid_inputs.append("INVALID_MIN_BARS_REQUIRED")
    if candles_valid is not True:
        invalid_inputs.append("INVALID_CANDLES")
    if candle_complete is not True:
        invalid_inputs.append("INCOMPLETE_CANDLE")

    if (
        candles_valid is not True
        or candle_complete is not True
        or not ok_bars
        or bars_int is None
        or not ok_min_bars
        or min_bars_int is None
        or bars_int < min_bars_int
        or not prob_valid
    ):
        _add_trigger("INSUFFICIENT_DATA")

    # 2. DELAYED_FEED (rejeita atraso negativo, NaN, Inf, bool, string inválida ou acima do limite)
    ok_delay, delay_val = _parse_finite_float(feed_delay_ms)
    ok_max_delay, max_delay_val = _parse_finite_float(max_delay_ms)
    if (
        not ok_delay
        or delay_val is None
        or not ok_max_delay
        or max_delay_val is None
        or max_delay_val < 0.0
        or delay_val < 0.0
        or delay_val > max_delay_val
    ):
        if not ok_delay or delay_val is None or delay_val < 0.0:
            invalid_inputs.append("INVALID_OR_NEGATIVE_FEED_DELAY")
        _add_trigger("DELAYED_FEED")

    # 3. POOR_CALIBRATION (rejeita calibração inválida/fora de [0,1] ou ausente quando exigida)
    ok_max_brier, max_brier_val = _parse_finite_float(max_brier)
    ok_max_ece, max_ece_val = _parse_finite_float(max_ece)
    if not ok_max_brier or max_brier_val is None or not ok_max_ece or max_ece_val is None:
        invalid_inputs.append("INVALID_CALIBRATION_LIMITS")
        _add_trigger("POOR_CALIBRATION")
    else:
        if require_calibration and calibration_brier is None and calibration_ece is None:
            invalid_inputs.append("MISSING_CALIBRATION")
            _add_trigger("POOR_CALIBRATION")
        if calibration_brier is not None:
            ok_brier, brier_val = _parse_finite_float(calibration_brier)
            if not ok_brier or brier_val is None or not (0.0 <= brier_val <= 1.0):
                invalid_inputs.append("INVALID_CALIBRATION_BRIER")
                _add_trigger("POOR_CALIBRATION")
            elif brier_val >= max_brier_val:
                _add_trigger("POOR_CALIBRATION")
        if calibration_ece is not None:
            ok_ece, ece_val = _parse_finite_float(calibration_ece)
            if not ok_ece or ece_val is None or not (0.0 <= ece_val <= 1.0):
                invalid_inputs.append("INVALID_CALIBRATION_ECE")
                _add_trigger("POOR_CALIBRATION")
            elif ece_val > max_ece_val:
                _add_trigger("POOR_CALIBRATION")

    # 4. LOW_CONFIDENCE
    ok_edge_min, min_edge_val = _parse_finite_float(min_prob_edge)
    if not ok_edge_min or min_edge_val is None or min_edge_val < 0.0:
        invalid_inputs.append("INVALID_MIN_PROB_EDGE")
        _add_trigger("LOW_CONFIDENCE")
    elif prob_valid and prob_info["directional_probability"] is not None:
        edge = abs(float(prob_info["directional_probability"]) - 0.5)
        if edge < min_edge_val:
            _add_trigger("LOW_CONFIDENCE")

    ok_min_conf, min_conf_val = _parse_finite_float(min_confidence)
    if not ok_min_conf or min_conf_val is None:
        invalid_inputs.append("INVALID_MIN_CONFIDENCE")
        _add_trigger("LOW_CONFIDENCE")
    elif confidence is not None:
        ok_conf, conf_val = _parse_finite_float(confidence)
        if not ok_conf or conf_val is None or not (0.0 <= conf_val <= 1.0):
            invalid_inputs.append("INVALID_CONFIDENCE")
            _add_trigger("LOW_CONFIDENCE")
        elif conf_val < min_conf_val:
            _add_trigger("LOW_CONFIDENCE")

    # 5. ENGINE_DIVERGENCE
    pipe_map = pipeline_result if isinstance(pipeline_result, Mapping) else {}
    pipe_reason = str(pipe_map.get("reason") or "")
    pipe_state = str(pipe_map.get("signal_state") or "")
    if (
        pipe_reason in (
            "MTF_DIVERGENCE_VETO",
            "CROSS_ASSET_DIVERGENCE_VETO",
            "FALSE_BREAKOUT_UP_VETO",
            "FALSE_BREAKOUT_DOWN_VETO",
        )
        or pipe_state == "SINAL_CONTRADITORIO"
    ):
        _add_trigger("ENGINE_DIVERGENCE")

    # 6. UNFAVORABLE_REGIME
    reg_raw = regime_label if regime_label is not None else pipe_map.get("regime")
    reg = str(reg_raw or "").strip().upper()
    if regime_uncertain is not False:
        if regime_uncertain is not True:
            invalid_inputs.append("INVALID_REGIME_UNCERTAIN")
        _add_trigger("UNFAVORABLE_REGIME")
    if (
        pipe_reason in ("VOLATILITY_SPIKE_BLOCK", "TIMEFRAME_GUARD_BLOCK", "TIMEFRAME_GUARD_VETO")
        or reg in ("EXTREME_VOL", "UNFAVORABLE", "SIDEWAYS_NO_EDGE", "HIGH_VOL_CHOP", "TRANSICAO_DE_REGIME")
    ):
        _add_trigger("UNFAVORABLE_REGIME")

    # 7. NO_STATISTICAL_EDGE (valida expected_value explícito e EV80 direcional coerente)
    ev_resolved: float | None = prob_info["ev80"]
    if expected_value is not None:
        ok_ev, ev_val = _parse_finite_float(expected_value)
        if not ok_ev or ev_val is None:
            invalid_inputs.append("INVALID_EXPECTED_VALUE")
            _add_trigger("NO_STATISTICAL_EDGE")
        else:
            ev_resolved = ev_val
            if ev_val <= 0.0:
                _add_trigger("NO_STATISTICAL_EDGE")
    elif prob_valid and ev_resolved is not None and ev_resolved <= 0.0:
        _add_trigger("NO_STATISTICAL_EDGE")

    if horizon_has_edge is not None and horizon_has_edge is not True:
        if not isinstance(horizon_has_edge, bool):
            invalid_inputs.append("INVALID_HORIZON_HAS_EDGE")
        _add_trigger("NO_STATISTICAL_EDGE")
    if pipe_reason in ("NEGATIVE_EXPECTED_VALUE", "HORIZON_WITHOUT_EDGE"):
        _add_trigger("NO_STATISTICAL_EDGE")

    # 4b. MODEL_UNCERTAINTY (Ciclo 46: incerteza epistêmica/variância do modelo)
    if model_uncertainty is not None:
        ok_u, u_val = _parse_finite_float(model_uncertainty)
        ok_umax, umax_val = _parse_finite_float(max_model_uncertainty)
        if not ok_u or u_val is None or not ok_umax or umax_val is None or u_val < 0.0 or umax_val < 0.0:
            invalid_inputs.append("INVALID_MODEL_UNCERTAINTY")
            _add_trigger("LOW_CONFIDENCE")
        elif u_val > umax_val:
            _add_trigger("LOW_CONFIDENCE")

    # 5b. ENGINE_DIVERGENCE numérico (Ciclo 46)
    if engine_divergence_score is not None:
        ok_div, div_val = _parse_finite_float(engine_divergence_score)
        ok_dmax, dmax_val = _parse_finite_float(max_engine_divergence)
        if not ok_div or div_val is None or not ok_dmax or dmax_val is None or div_val < 0.0 or dmax_val < 0.0:
            invalid_inputs.append("INVALID_ENGINE_DIVERGENCE")
            _add_trigger("ENGINE_DIVERGENCE")
        elif div_val > dmax_val:
            _add_trigger("ENGINE_DIVERGENCE")

    # 2b. CANDLE_SYNC_GUARD (Ciclo 53: bloqueio fail-closed consistente em todas as rotas)
    if sync_guard_result is not None:
        sg_valid = (sync_guard_result.get("valid", True) is True) and (sync_guard_result.get("accepted", True) is True)
        if not sg_valid:
            sg_reason = str(sync_guard_result.get("reason") or "SYNC_BLOCKED")
            invalid_inputs.append(f"SYNC_GUARD_{sg_reason}")
            if "INCOMPLETE" in sg_reason or "DUPLICATE" in sg_reason or "OUT_OF_ORDER" in sg_reason or "WARMUP" in sg_reason:
                _add_trigger("INSUFFICIENT_DATA")
            else:
                _add_trigger("DELAYED_FEED")

    # 6b. VOLATILITY_INSTABILITY (Ciclo 45/46: previsão de volatilidade como guarda, sem confundir com direção)
    if volatility_instability is not False:
        if volatility_instability is not True:
            invalid_inputs.append("INVALID_VOLATILITY_INSTABILITY")
        _add_trigger("UNFAVORABLE_REGIME")

    # Diagnóstico de colapso de cobertura (Ciclo 46: evita inflar WR derrubando ~99% dos sinais)
    coverage_warning: str | None = None
    if coverage_ratio is not None:
        ok_cov, cov_val = _parse_finite_float(coverage_ratio)
        ok_cmin, cmin_val = _parse_finite_float(min_coverage_ratio)
        if not ok_cov or cov_val is None or not ok_cmin or cmin_val is None or not (0.0 <= cov_val <= 1.0):
            invalid_inputs.append("INVALID_COVERAGE_RATIO")
            coverage_warning = "INVALID_COVERAGE_RATIO"
        elif cov_val < cmin_val:
            coverage_warning = "COVERAGE_COLLAPSE_WARNING"

    should_abstain = len(triggers) > 0
    resolved_direction = "AGUARDAR"
    if not should_abstain and prob_valid:
        resolved_direction = str(prob_info["direction"])
        if resolved_direction not in ("COMPRA", "VENDA"):
            should_abstain = True
            _add_trigger("LOW_CONFIDENCE")
            resolved_direction = "AGUARDAR"

    return {
        "should_abstain": should_abstain,
        "decision": resolved_direction,
        "triggers": triggers,
        "primary_trigger": triggers[0] if triggers else None,
        "evaluated_triggers": list(CYCLE17_ABSTENTION_TRIGGERS),
        "p_up": prob_info["p_up"],
        "p_down": prob_info["p_down"],
        "directional_probability": prob_info["directional_probability"],
        "ev80": ev_resolved,
        "invalid_inputs": invalid_inputs,
        "coverage_warning": coverage_warning,
    }


run_14_engine_pipeline = evaluate_integrated_engines


def diagnose_abstention_coverage(
    *,
    total_opportunities: int,
    called_trades: int,
    wins: int,
    min_coverage_ratio: float = 0.02,
    min_sample_size: int = 200,
) -> dict[str, Any]:
    """Audita se um filtro de abstenção reduziu cobertura a ponto de inflar WR artificialmente (Ciclo 46)."""
    tot = max(int(total_opportunities), 0)
    called = max(int(called_trades), 0)
    w = max(int(wins), 0)
    cov = (called / float(tot)) if tot > 0 else 0.0
    wr = (w / float(called)) if called > 0 else None
    collapse = cov < float(min_coverage_ratio) or called < int(min_sample_size)
    return {
        "total_opportunities": tot,
        "called_trades": called,
        "abstained_trades": max(tot - called, 0),
        "coverage_ratio": round(cov, 6),
        "win_rate": round(wr, 5) if wr is not None else None,
        "coverage_collapse": collapse,
        "warning": "COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK" if collapse else None,
    }


# ---------------------------------------------------------------------------
# Ciclos 61–62 — Auditoria do Grafo dos 14 Motores e Integração Experimental
# ---------------------------------------------------------------------------

ENGINE_RUNTIME_MAP: dict[str, dict[str, Any]] = {
    "1_trend": {"module": "backend/app/engine.py", "runtime_status": "CONNECTED_UPSTREAM", "causal": True, "influences_decision": True},
    "2_momentum": {"module": "backend/app/engine.py", "runtime_status": "CONNECTED_UPSTREAM", "causal": True, "influences_decision": True},
    "3_volatility_context": {"module": "backend/app/timeframe_guards.py", "runtime_status": "CONNECTED_PIPELINE", "causal": True, "influences_decision": True},
    "4_price_action_microstructure": {"module": "backend/app/microstructure.py", "runtime_status": "CONNECTED_PIPELINE", "causal": True, "influences_decision": True},
    "5_support_resistance": {"module": "backend/app/engine.py", "runtime_status": "CONNECTED_UPSTREAM", "causal": True, "influences_decision": True},
    "6_pattern_recognition": {"module": "backend/app/market_pattern_engine.py", "runtime_status": "CONNECTED_BUNDLED_AND_EXPERIMENTAL", "causal": True, "influences_decision": True},
    "7_market_regime_hmm": {"module": "backend/app/hmm.py", "runtime_status": "EXPERIMENTAL_RUNTIME_WIRED_C62", "causal": True, "influences_decision": True},
    "8_ai_prediction": {"module": "backend/app/engine.py", "runtime_status": "CONNECTED_UPSTREAM", "causal": True, "influences_decision": True},
    "9_meta_label": {"module": "backend/app/meta_labeling.py", "runtime_status": "EXPERIMENTAL_RUNTIME_WIRED_C62", "causal": True, "influences_decision": True},
    "10_probability_calibration": {"module": "backend/app/stratified_calibration.py", "runtime_status": "CONNECTED_PIPELINE", "causal": True, "influences_decision": True},
    "11_consensus_mtf": {"module": "backend/app/mtf_confluence.py", "runtime_status": "CONNECTED_PIPELINE", "causal": True, "influences_decision": True},
    "12_risk_filter": {"module": "backend/app/engine_pipeline.py", "runtime_status": "CONNECTED_PIPELINE", "causal": True, "influences_decision": True},
    "13_loss_analyzer": {"module": "backend/app/loss_analyzer.py", "runtime_status": "EX_POST_AND_EX_ANTE_EXPERIMENTAL_C62", "causal": True, "influences_decision": True},
    "14_timeframe_guard": {"module": "backend/app/timeframe_guards.py", "runtime_status": "CONNECTED_PIPELINE", "causal": True, "influences_decision": True},
}


def audit_14_engine_graph() -> dict[str, Any]:
    """Retorna o mapa completo de dependências e status runtime dos 14 motores (Ciclo 61)."""
    connected = [k for k, v in ENGINE_RUNTIME_MAP.items() if "CONNECTED" in v["runtime_status"]]
    experimental = [k for k, v in ENGINE_RUNTIME_MAP.items() if "EXPERIMENTAL" in v["runtime_status"]]
    return {
        "total_engines": len(ENGINE_DEPENDENCY_GRAPH),
        "connected_core_count": len(connected),
        "experimental_wired_count": len(experimental),
        "dependencies": {k: list(v) for k, v in ENGINE_DEPENDENCY_GRAPH.items()},
        "runtime_map": ENGINE_RUNTIME_MAP,
    }


def compute_experimental_hmm_params(close: np.ndarray, *, min_bars: int = 30) -> dict[str, Any] | None:
    """Ajusta HMM causal estritamente sobre candles fechados anteriores close[:-1] (Ciclo 62).

    Retorna None em caso de dados insuficientes ou erro (fail-closed).
    """
    try:
        c = np.asarray(close, dtype=float)
        if len(c) <= min_bars or not np.all(np.isfinite(c)):
            return None
        hist = c[:-1]
        rets = np.diff(hist) / np.maximum(hist[:-1], 1e-12)
        if len(rets) < min_bars - 1 or not np.all(np.isfinite(rets)):
            return None
        return fit_hmm(rets, n_iter=10, seed=0)
    except Exception:
        return None


# =====================================================================
# CICLO 87 — SISTEMA DE ABSTENCAO EXPLICAVEL E AUDITAVEL (10 GATILHOS)
# =====================================================================

EXPLAINABLE_ABSTENTION_TRIGGERS: tuple[str, ...] = (
    "INCOMPLETE_CANDLE",
    "DELAYED_CANDLE",
    "BAD_TEMPORAL_SEQUENCE",
    "FEED_DISCONNECTED",
    "UNSTABLE_REGIME",
    "INSUFFICIENT_CALIBRATION",
    "MISSING_SETTLEMENT_EVIDENCE",
    "REFERENCE_DIVERGENCE",
    "NEGATIVE_EV_LOWER_BOUND",
    "ARTIFICIALLY_COLLAPSED_COVERAGE",
)


def build_explainable_abstention_record(
    *,
    reason_code: str,
    timestamp_ms: int,
    triggering_data: Mapping[str, Any],
    component: str,
) -> dict[str, Any]:
    """Cria registro auditavel individual de bloqueio com hash SHA-256 deterministico."""
    import hashlib as _hashlib
    import json as _json

    payload = {
        "reason_code": str(reason_code),
        "timestamp_ms": int(timestamp_ms),
        "triggering_data": dict(triggering_data),
        "component": str(component),
    }
    canonical = _json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    payload["auditable_record_sha256"] = _hashlib.sha256(canonical).hexdigest()
    return payload


def evaluate_explainable_abstention(
    *,
    timestamp_ms: int,
    candle_complete: bool = True,
    candle_delay_ms: float = 0.0,
    max_candle_delay_ms: float = 10_000.0,
    temporal_sequence_valid: bool = True,
    feed_connected: bool = True,
    regime_stable: bool = True,
    regime_diagnostics: Mapping[str, Any] | None = None,
    calibration_reliable: bool = True,
    calibration_diagnostics: Mapping[str, Any] | None = None,
    settlement_evidence_present: bool = False,
    reference_divergence_bps: float = 0.0,
    max_reference_divergence_bps: float = 2.0,
    ev_lower_bound: float = -0.10,
    min_ev_lower_bound: float = 0.0,
    coverage_ratio: float = 1.0,
    min_coverage_ratio: float = 0.05,
    ev_vs_coverage_curve: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Avalia todos os 10 gatilhos obrigatorios do Ciclo 87 e explica cada AGUARDAR com trilha SHA-256."""
    blocks: list[dict[str, Any]] = []

    def _block(code: str, data: Mapping[str, Any], comp: str) -> None:
        blocks.append(
            build_explainable_abstention_record(
                reason_code=code,
                timestamp_ms=int(timestamp_ms),
                triggering_data=data,
                component=comp,
            )
        )

    # 1. INCOMPLETE_CANDLE
    if candle_complete is not True:
        _block("INCOMPLETE_CANDLE", {"candle_complete": candle_complete}, "settlement_sync_audit.CandleSyncGuard")

    # 2. DELAYED_CANDLE
    ok_d, d_val = _parse_finite_float(candle_delay_ms)
    if not ok_d or d_val is None or d_val < 0.0 or d_val > float(max_candle_delay_ms):
        _block(
            "DELAYED_CANDLE",
            {"candle_delay_ms": candle_delay_ms, "max_candle_delay_ms": max_candle_delay_ms},
            "settlement_sync_audit.CandleSyncGuard",
        )

    # 3. BAD_TEMPORAL_SEQUENCE
    if temporal_sequence_valid is not True:
        _block("BAD_TEMPORAL_SEQUENCE", {"temporal_sequence_valid": temporal_sequence_valid}, "candles.check_integrity")

    # 4. FEED_DISCONNECTED
    if feed_connected is not True:
        _block("FEED_DISCONNECTED", {"feed_connected": feed_connected}, "xglobal.feed_monitor")

    # 5. UNSTABLE_REGIME
    if regime_stable is not True:
        _block(
            "UNSTABLE_REGIME",
            {"regime_stable": regime_stable, "diagnostics": dict(regime_diagnostics or {})},
            "regime_intelligence.BayesianOnlineChangePointDetector",
        )

    # 6. INSUFFICIENT_CALIBRATION
    if calibration_reliable is not True:
        _block(
            "INSUFFICIENT_CALIBRATION",
            {"calibration_reliable": calibration_reliable, "diagnostics": dict(calibration_diagnostics or {})},
            "stratified_calibration.CalibrationQualityMonitor",
        )

    # 7. MISSING_SETTLEMENT_EVIDENCE
    if settlement_evidence_present is not True:
        _block(
            "MISSING_SETTLEMENT_EVIDENCE",
            {"settlement_evidence_present": settlement_evidence_present, "status": "BROKER_RECEIPT_MISSING"},
            "settlement_verification.BrokerReceiptImporter",
        )

    # 8. REFERENCE_DIVERGENCE
    ok_div, div_val = _parse_finite_float(reference_divergence_bps)
    if not ok_div or div_val is None or abs(div_val) > float(max_reference_divergence_bps):
        _block(
            "REFERENCE_DIVERGENCE",
            {"reference_divergence_bps": reference_divergence_bps, "max_bps": max_reference_divergence_bps},
            "settlement_verification.SettlementReconciler",
        )

    # 9. NEGATIVE_EV_LOWER_BOUND
    ok_ev, ev_val = _parse_finite_float(ev_lower_bound)
    if not ok_ev or ev_val is None or ev_val <= float(min_ev_lower_bound):
        _block(
            "NEGATIVE_EV_LOWER_BOUND",
            {"ev_lower_bound": ev_lower_bound, "min_ev_lower_bound": min_ev_lower_bound},
            "probabilistic_forecast.compute_ev_lower_confidence_bound",
        )

    # 10. ARTIFICIALLY_COLLAPSED_COVERAGE
    ok_cov, cov_val = _parse_finite_float(coverage_ratio)
    if not ok_cov or cov_val is None or cov_val < float(min_coverage_ratio):
        _block(
            "ARTIFICIALLY_COLLAPSED_COVERAGE",
            {"coverage_ratio": coverage_ratio, "min_coverage_ratio": min_coverage_ratio},
            "consensus_optimizer.detect_coverage_collapse",
        )

    abstain = len(blocks) > 0
    reason_codes = [b["reason_code"] for b in blocks]
    explanation_pt = (
        f"AGUARDAR acionado por {len(blocks)} bloqueio(s): {', '.join(reason_codes)}."
        if abstain
        else "Nenhum bloqueio de abstencao acionado (execucao real permanece desativada)."
    )

    return {
        "decision": "AGUARDAR" if abstain else "ELIGIBLE_OBSERVATION_ONLY",
        "abstain": abstain,
        "block_count": len(blocks),
        "reason_codes": reason_codes,
        "blocks": blocks,
        "explanation_pt": explanation_pt,
        "ev_vs_coverage_curve": list(ev_vs_coverage_curve) if ev_vs_coverage_curve is not None else [],
        "guardrails": {
            "REAL_ORDERS": 0,
            "LIVE_EXECUTION": "DISABLED",
            "MARTINGALE": "1.0x_HARD_BLOCKED",
        },
    }
