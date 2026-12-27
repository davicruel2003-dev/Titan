"""Frente AE — Precisão Seletiva e Melhoria Comprovável da Assertividade do TITAN VISION AI.

Desenvolvimento 100% offline, isolado, sem produção e sem acesso ao holdout congelado.
Reutiliza os 11 motores existentes do TITAN sem duplicação e avalia de forma pareada,
estritamente causal e fora da amostra (walk-forward com purge/embargo, bootstrap em blocos
e correção BH/FDR) se filtros de qualidade de dados, incerteza/calibração/regime e
concordância estrutural melhoram a precisão seletiva em relação ao baseline congelado.

TRAVAS PERMANENTES:
- REAL_ORDERS = 0
- LIVE_EXECUTION = DISABLED
- LIVE_COLLECTION_ENABLED = False
- LIVE_BROKER_CONNECTION_ENABLED = False
- XGLOBAL_DEPENDENCY_ENABLED = False
- PAID_MANDATORY_DEPENDENCY = False
- HOLDOUT = FROZEN_AND_UNTOUCHED
- SYNTHETIC_DATA = PROHIBITED
- MARTINGALE = 1.0x_HARD_BLOCKED
- predictive_influence_authorized = False
- can_override_operational_contract = False
- can_change_decision_from_aguardar = False
- DECISION = AGUARDAR
"""

from __future__ import annotations

import glob
import hashlib
import json
import math
import pathlib
import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

# Reutilização explícita dos 11 motores existentes (sem duplicação)
from .candle_quality_gate import (
    CandleQualityReport,
    _is_valid_ohlcv,
    evaluate_candle_quality_gate,
)
from .causal_edge_features import (
    audit_feature_redundancy,
    compute_causal_edge_features,
)
from .consensus_optimizer import (
    evaluate_coverage_tradeoff,
    evaluate_principled_consensus,
)
from .front_aa_evidence_governance import (
    verify_protected_files_integrity,
)
from .front_n_operational_domain_contract import (
    get_front_n_guardrails,
)
from .front_r_visual_predictive_layer import (
    extract_causal_visual_feature_matrix,
)
from .front_t_incremental_predictive_audit import (
    aggregate_ohlcv_causal,
    apply_bh_fdr_and_bonferroni,
    moving_block_bootstrap_ci,
)
from .front_z_economic_robustness import (
    CostComponent,
    build_asset_cost_ledger,
    combine_cost_components,
)
from .regime_classifier import classify_regime_rule_based
from .regime_intelligence import BayesianOnlineChangePointDetector
from .safety import safety_snapshot
from .settlement_verification import classify_provenance_state
from .signal_selector import classify_signal_state
from .stratified_calibration import (
    StratifiedPlattCalibrator,
    calibration_diagnostics,
    evaluate_calibration_alerts,
)


# ---------------------------------------------------------------------------
# Travas permanentes e governança
# ---------------------------------------------------------------------------

DECISION = "AGUARDAR"

FRONT_AE_LOCK_STATE: dict[str, Any] = {
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_COLLECTION_ENABLED": False,
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "predictive_influence_authorized": False,
    "can_override_operational_contract": False,
    "can_change_decision_from_aguardar": False,
    "DECISION": DECISION,
}

UNOBSERVED_COSTS_TAXONOMY: dict[str, str] = {
    "slippage_bps": "UNKNOWN",
    "sub_bar_latency_ms": "UNKNOWN",
    "market_impact_bps": "UNKNOWN",
    "orderbook_depth_l2_plus": "UNKNOWN",
    "real_execution_fills": "UNKNOWN",
}

CLASSIFICATION_VALUES = frozenset(
    {"COMPROVADA", "NÃO COMPROVADA", "INCONCLUSIVA", "REPROVADA"}
)

DEFAULT_TAKER_FEE_RT_BPS = 8.0  # Binance UM Futures documented taker fee (4 bps x 2)


def get_front_ae_lock_state() -> dict[str, Any]:
    """Retorna cópia imutável das 12 travas permanentes + DECISION=AGUARDAR."""
    return dict(FRONT_AE_LOCK_STATE)


def inventory_reused_engines() -> list[dict[str, Any]]:
    """Inventário formal dos 11 motores existentes reutilizados pela Frente AE."""
    return [
        {
            "engine": "Causal Core Features",
            "module": "backend/app/causal_edge_features.py",
            "reused_symbols": ["compute_causal_edge_features", "audit_feature_redundancy"],
            "independent_information": "Retornos logarítmicos causais, volatilidade realizada, inclinação OLS, assimetria e eficiência de preço.",
            "duplicated": False,
        },
        {
            "engine": "Stratified Calibration",
            "module": "backend/app/stratified_calibration.py",
            "reused_symbols": [
                "StratifiedPlattCalibrator",
                "calibration_diagnostics",
                "evaluate_calibration_alerts",
            ],
            "independent_information": "Calibração probabilística fora da amostra (fit exclusivo em DEV) e diagnóstico ECE/Brier.",
            "duplicated": False,
        },
        {
            "engine": "Explainable Abstention",
            "module": "backend/app/signal_selector.py",
            "reused_symbols": ["classify_signal_state"],
            "independent_information": "Taxonomia estruturada de estados e abstenção explicável (abstenção nunca conta como WIN).",
            "duplicated": False,
        },
        {
            "engine": "Consensus Optimizer",
            "module": "backend/app/consensus_optimizer.py",
            "reused_symbols": ["evaluate_principled_consensus", "evaluate_coverage_tradeoff"],
            "independent_information": "Consenso sem votação artificial, controle de entropia/incerteza e curva cobertura vs precisão.",
            "duplicated": False,
        },
        {
            "engine": "Candle Quality Gate",
            "module": "backend/app/candle_quality_gate.py",
            "reused_symbols": ["evaluate_candle_quality_gate", "CandleQualityReport", "_is_valid_ohlcv"],
            "independent_information": "Integridade OHLCV, gaps temporais, duplicidade, atraso de feed e sincronização de expiração.",
            "duplicated": False,
        },
        {
            "engine": "Settlement Verification",
            "module": "backend/app/settlement_verification.py",
            "reused_symbols": ["classify_provenance_state"],
            "independent_information": "Rastreabilidade e classificação de proveniência de dados/liquidação.",
            "duplicated": False,
        },
        {
            "engine": "BOCPD Risk Control",
            "module": "backend/app/regime_intelligence.py + backend/app/regime_classifier.py",
            "reused_symbols": ["BayesianOnlineChangePointDetector", "classify_regime_rule_based"],
            "independent_information": "Probabilidade causal online de ponto de mudança (changepoint) e regime estrutural de volatilidade/tendência.",
            "duplicated": False,
        },
        {
            "engine": "Overlays Visuais R1–R5",
            "module": "backend/app/front_r_visual_predictive_layer.py",
            "reused_symbols": ["extract_causal_visual_feature_matrix"],
            "independent_information": "EMA9, EMA21, SMA50, inclinações, distância normalizada, canal causal e swings confirmados (mantidos estritamente descritivos na UI; predictive_influence_authorized=False).",
            "duplicated": False,
        },
        {
            "engine": "Scanner Visual",
            "module": "backend/app/scanner.py + backend/app/front_r_visual_predictive_layer.py",
            "reused_symbols": ["Scanner", "build_internal_scanner_r4"],
            "independent_information": "Diagnóstico descritivo interno do TITAN (sem alterar sinal público nem retreinar).",
            "duplicated": False,
        },
        {
            "engine": "Central de Evidências",
            "module": "backend/app/front_aa_evidence_governance.py",
            "reused_symbols": ["verify_protected_files_integrity"],
            "independent_information": "Integridade dos 5 hashes protegidos e governança de promoção de estado.",
            "duplicated": False,
        },
        {
            "engine": "Contratos de Domínio e Governança",
            "module": "backend/app/front_n_operational_domain_contract.py + backend/app/front_z_economic_robustness.py + backend/app/safety.py",
            "reused_symbols": [
                "get_front_n_guardrails",
                "build_asset_cost_ledger",
                "combine_cost_components",
                "CostComponent",
                "safety_snapshot",
            ],
            "independent_information": "Travas permanentes, separação de domínios e ledger de custos observados vs UNKNOWN.",
            "duplicated": False,
        },
    ]


# ---------------------------------------------------------------------------
# Filtro A — Qualidade dos Dados (estritamente causal)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DataQualityFilterConfig:
    expected_bar_ms: int = 60_000
    max_ts_divergence_ms: int = 5_000
    max_obs_lag_ms: float = 15_000.0
    max_stale_age_ms: float = 30_000.0
    max_spread_bps: float = 50.0


def evaluate_data_quality_filter(
    *,
    open_ts: np.ndarray,
    close_ts: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    config: DataQualityFilterConfig | None = None,
    book_missing: np.ndarray | None = None,
    book_stale: np.ndarray | None = None,
    observation_age_ms: np.ndarray | None = None,
    effective_obs_lag_ms: np.ndarray | None = None,
    bar_invalid_event_count: np.ndarray | None = None,
    bar_future_rejected_count: np.ndarray | None = None,
    spread_bps: np.ndarray | None = None,
) -> dict[str, Any]:
    """Avalia qualidade causal de cada barra OHLCV + L1.

    Qualquer violação (candle incompleto, atrasado, gap temporal, duplicidade,
    evento fora de ordem, dado stale, inconsistência OHLC ou divergência de timestamp)
    marca a barra para abstenção explícita com códigos de motivo rastreáveis.
    Estritamente causal: barra i depende apenas de [0..i].
    """
    cfg = config or DataQualityFilterConfig()
    n = int(len(close))
    valid_mask = np.ones(n, dtype=bool)
    reasons: list[list[str]] = [[] for _ in range(n)]
    reason_counts: dict[str, int] = {}

    def _flag(idx: int, code: str) -> None:
        valid_mask[idx] = False
        reasons[idx].append(code)
        reason_counts[code] = reason_counts.get(code, 0) + 1

    for i in range(n):
        o_v = float(open_[i])
        h_v = float(high[i])
        l_v = float(low[i])
        c_v = float(close[i])
        v_v = float(volume[i])
        t_open = int(open_ts[i])
        t_close = int(close_ts[i])

        # 1. Candle incompleto / valores não finitos
        if not (
            math.isfinite(o_v)
            and math.isfinite(h_v)
            and math.isfinite(l_v)
            and math.isfinite(c_v)
            and math.isfinite(v_v)
        ):
            _flag(i, "ABSTAIN_DATA_QUALITY_INCOMPLETE_NONFINITE")
            continue

        # 2. Inconsistência OHLCV (equivalente exato a candle_quality_gate._is_valid_ohlcv)
        if (
            o_v <= 0.0
            or h_v <= 0.0
            or l_v <= 0.0
            or c_v <= 0.0
            or v_v < 0.0
            or h_v < l_v
            or h_v < max(o_v, c_v)
            or l_v > min(o_v, c_v)
        ):
            _flag(i, "ABSTAIN_DATA_QUALITY_OHLC_INCONSISTENT")

        # 3. Candle incompleto por timestamp (close_ts <= open_ts)
        if t_close <= t_open:
            _flag(i, "ABSTAIN_DATA_QUALITY_INCOMPLETE_CANDLE")
        else:
            # 4. Divergência de timestamp (duração do candle diverge do bar_ms esperado)
            expected_close = t_open + cfg.expected_bar_ms - 1
            if abs(t_close - expected_close) > cfg.max_ts_divergence_ms:
                _flag(i, "ABSTAIN_DATA_QUALITY_TIMESTAMP_DIVERGENCE")

        # 5. Duplicidade, fora de ordem e gap temporal (estritamente causal: i vs i-1)
        if i > 0:
            prev_open = int(open_ts[i - 1])
            dt = t_open - prev_open
            if dt == 0:
                _flag(i, "ABSTAIN_DATA_QUALITY_DUPLICATE_TIMESTAMP")
            elif dt < 0:
                _flag(i, "ABSTAIN_DATA_QUALITY_OUT_OF_ORDER")
            elif dt > cfg.expected_bar_ms:
                _flag(i, "ABSTAIN_DATA_QUALITY_TEMPORAL_GAP")

        # 6. Dados L1 ausentes / stale / atrasados / eventos inválidos
        if book_missing is not None and bool(book_missing[i]):
            _flag(i, "ABSTAIN_DATA_QUALITY_L1_MISSING")
        if book_stale is not None and bool(book_stale[i]):
            _flag(i, "ABSTAIN_DATA_QUALITY_STALE_DATA")
        if observation_age_ms is not None:
            age = float(observation_age_ms[i])
            if math.isfinite(age) and age > cfg.max_stale_age_ms:
                _flag(i, "ABSTAIN_DATA_QUALITY_STALE_AGE")
        if effective_obs_lag_ms is not None:
            lag = float(effective_obs_lag_ms[i])
            if math.isfinite(lag) and lag > cfg.max_obs_lag_ms:
                _flag(i, "ABSTAIN_DATA_QUALITY_DELAYED_CANDLE")
        if bar_invalid_event_count is not None and int(bar_invalid_event_count[i]) > 0:
            _flag(i, "ABSTAIN_DATA_QUALITY_INVALID_EVENTS")
        # Nota: bar_future_rejected_count registra ticks pós-fechamento já descartados
        # pelo parser causal v2 (não representa corrupção da barra fechada).
        if spread_bps is not None:
            sp = float(spread_bps[i])
            if not math.isfinite(sp) or sp < 0.0 or sp > cfg.max_spread_bps:
                _flag(i, "ABSTAIN_DATA_QUALITY_ABNORMAL_SPREAD")

    return {
        "valid_mask": valid_mask,
        "reasons": reasons,
        "reason_counts": reason_counts,
        "total_bars": n,
        "valid_bars": int(np.sum(valid_mask)),
        "abstained_bars": int(n - np.sum(valid_mask)),
    }


# ---------------------------------------------------------------------------
# Filtro B — Estrutura de Mercado e Concordância (sem dupla contagem)
# ---------------------------------------------------------------------------

def _causal_ema(values: np.ndarray, period: int) -> np.ndarray:
    n = len(values)
    out = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[0] = float(values[0])
    for i in range(1, n):
        v = float(values[i])
        out[i] = alpha * v + (1.0 - alpha) * out[i - 1] if math.isfinite(v) else out[i - 1]
    return out


def _causal_htf_trend_sign(close: np.ndarray, htf_factor: int = 4) -> np.ndarray:
    """Calcula direção de tendência em escala temporal superior de forma estritamente causal.

    Usa somente barras fechadas da escala superior (atualiza apenas quando um bloco
    de htf_factor barras fecha, evitando qualquer vazamento intrabarra).
    """
    n = len(close)
    htf_sign = np.zeros(n, dtype=np.int8)
    if n < htf_factor * 6:
        return htf_sign

    htf_closes: list[float] = []
    current_sign = 0
    alpha_fast = 2.0 / (5.0 + 1.0)
    alpha_slow = 2.0 / (13.0 + 1.0)
    ema_fast = math.nan
    ema_slow = math.nan

    for i in range(n):
        if (i + 1) % htf_factor == 0:
            c_v = float(close[i])
            htf_closes.append(c_v)
            if math.isnan(ema_fast):
                ema_fast = c_v
                ema_slow = c_v
            else:
                ema_fast = alpha_fast * c_v + (1.0 - alpha_fast) * ema_fast
                ema_slow = alpha_slow * c_v + (1.0 - alpha_slow) * ema_slow
            if len(htf_closes) >= 6:
                diff = (ema_fast - ema_slow) / max(abs(c_v), 1e-12)
                if diff > 0.0003:
                    current_sign = 1
                elif diff < -0.0003:
                    current_sign = -1
                else:
                    current_sign = 0
        htf_sign[i] = current_sign
    return htf_sign


def evaluate_structural_concordance_filter(
    *,
    close: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    candidate_direction: np.ndarray,
    htf_factor: int = 4,
    min_orthogonal_votes: int = 2,
) -> dict[str, Any]:
    """Avalia estrutura de mercado e concordância evitando dupla contagem de indicadores correlacionados.

    Reutiliza extract_causal_visual_feature_matrix (Frente R: EMA9, EMA21, SMA50,
    inclinações, distância, canal causal, swings confirmados), mantendo os overlays R1–R5
    estritamente descritivos na UI (predictive_influence_authorized = False).

    Agrupa indicadores correlacionados em APENAS 3 grupos ortogonais (1 voto cada):
      1. Grupo Tendência-MA (EMA9/EMA21/SMA50 + inclinações + distância -> 1 voto consolidado)
      2. Grupo Estrutura-Preço (canal causal, swings confirmados, rompimento/pullback -> 1 voto consolidado)
      3. Grupo Escala Temporal Superior / MTF (EMA causal de barras fechadas HTF -> 1 voto consolidado)

    Abstém quando há conflito entre tendência e estrutura, conflito MTF explícito
    ou concordância ortogonal insuficiente.
    """
    n = len(close)
    feat_mat, feat_names = extract_causal_visual_feature_matrix(
        close.astype(np.float64),
        high.astype(np.float64),
        low.astype(np.float64),
        channel_window=20,
        swing_confirm_bars=2,
    )
    name_to_idx = {name: idx for idx, name in enumerate(feat_names)}

    # Grupo 1: Tendência-MA consolidada (NÃO conta EMA9, EMA21, SMA50 e slopes como votos independentes)
    ema9_dist = feat_mat[:, name_to_idx["r1_dist_ema9_bps"]]
    ema21_dist = feat_mat[:, name_to_idx["r1_dist_ema21_bps"]]
    sma50_dist = feat_mat[:, name_to_idx["r1_dist_sma50_bps"]]
    ema9_slope = feat_mat[:, name_to_idx["r1_slope_ema9_bps"]]
    ema21_slope = feat_mat[:, name_to_idx["r1_spread_9_21_bps"]]

    # Grupo 2: Estrutura de preço (canal causal + swings confirmados)
    channel_pos = feat_mat[:, name_to_idx["r2_channel_pos"]]
    channel_slope = feat_mat[:, name_to_idx["r2_channel_slope_bps"]]
    dist_swing_high = feat_mat[:, name_to_idx["r3_dist_last_sh_bps"]] / 10_000.0
    dist_swing_low = feat_mat[:, name_to_idx["r3_dist_last_sl_bps"]] / 10_000.0

    # Grupo 3: Escala temporal superior estritamente causal
    htf_sign = _causal_htf_trend_sign(close, htf_factor=htf_factor)

    allow_mask = np.zeros(n, dtype=bool)
    reasons: list[list[str]] = [[] for _ in range(n)]
    reason_counts: dict[str, int] = {}
    group_votes_mat = np.zeros((n, 3), dtype=np.int8)

    for i in range(n):
        direction = int(candidate_direction[i])
        if direction == 0:
            reasons[i].append("ABSTAIN_NO_CANDIDATE_DIRECTION")
            reason_counts["ABSTAIN_NO_CANDIDATE_DIRECTION"] = (
                reason_counts.get("ABSTAIN_NO_CANDIDATE_DIRECTION", 0) + 1
            )
            continue

        # Warmup mínimo para SMA50 e canal causal
        if i < 55:
            reasons[i].append("ABSTAIN_STRUCTURE_WARMUP")
            reason_counts["ABSTAIN_STRUCTURE_WARMUP"] = (
                reason_counts.get("ABSTAIN_STRUCTURE_WARMUP", 0) + 1
            )
            continue

        # Voto consolidado do Grupo 1 (Tendência-MA): 1 voto único {-1, 0, +1}
        ma_score = (
            (1.0 if ema9_dist[i] > 0 else -1.0 if ema9_dist[i] < 0 else 0.0)
            + (1.0 if ema21_dist[i] > 0 else -1.0 if ema21_dist[i] < 0 else 0.0)
            + (1.0 if sma50_dist[i] > 0 else -1.0 if sma50_dist[i] < 0 else 0.0)
            + (1.0 if ema9_slope[i] > 0 else -1.0 if ema9_slope[i] < 0 else 0.0)
            + (1.0 if ema21_slope[i] > 0 else -1.0 if ema21_slope[i] < 0 else 0.0)
        )
        v_ma = 1 if ma_score >= 3.0 else (-1 if ma_score <= -3.0 else 0)

        # Voto consolidado do Grupo 2 (Estrutura: canal + swings): 1 voto único {-1, 0, +1}
        ch_p = float(channel_pos[i])
        ch_s = float(channel_slope[i])
        d_sh = float(dist_swing_high[i])
        d_sl = float(dist_swing_low[i])
        struct_bull = (ch_s > 0 and 0.15 <= ch_p <= 0.85) or (d_sl < 0.004 and ch_s >= 0)
        struct_bear = (ch_s < 0 and 0.15 <= ch_p <= 0.85) or (d_sh < 0.004 and ch_s <= 0)
        if struct_bull and not struct_bear:
            v_struct = 1
        elif struct_bear and not struct_bull:
            v_struct = -1
        else:
            v_struct = 0

        # Voto consolidado do Grupo 3 (MTF): 1 voto único {-1, 0, +1}
        v_htf = int(htf_sign[i])

        group_votes_mat[i, 0] = v_ma
        group_votes_mat[i, 1] = v_struct
        group_votes_mat[i, 2] = v_htf

        bar_reasons: list[str] = []
        if v_ma != 0 and v_struct != 0 and v_ma == -v_struct:
            bar_reasons.append("ABSTAIN_STRUCTURE_TREND_DIVERGENCE")
        if v_htf != 0 and v_htf == -direction:
            bar_reasons.append("ABSTAIN_STRUCTURE_MTF_CONFLICT")

        aligned_votes = (
            int(v_ma == direction)
            + int(v_struct == direction)
            + int(v_htf == direction)
        )
        if aligned_votes < min_orthogonal_votes:
            bar_reasons.append("ABSTAIN_STRUCTURE_LOW_ORTHOGONAL_CONCORDANCE")

        if bar_reasons:
            reasons[i].extend(bar_reasons)
            for code in bar_reasons:
                reason_counts[code] = reason_counts.get(code, 0) + 1
        else:
            allow_mask[i] = True

    return {
        "allow_mask": allow_mask,
        "reasons": reasons,
        "reason_counts": reason_counts,
        "group_votes": group_votes_mat,
        "orthogonal_groups": ["TREND_MA_CONSOLIDATED", "PRICE_STRUCTURE_CHANNEL_SWINGS", "HIGHER_TIMEFRAME_MTF"],
        "overlays_r1_r5_descriptive_only": True,
        "predictive_influence_authorized": False,
    }


# ---------------------------------------------------------------------------
# Filtro C — Incerteza, Calibração e Estabilidade de Regime (BOCPD)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class UncertaintyFilterConfig:
    min_prob_margin: float = 0.04          # |p_cal - 0.5| >= 0.04
    max_binary_entropy: float = 0.992      # bits
    cp_veto_threshold: float = 0.35        # BOCPD changepoint probability veto
    min_stable_run: int = 8                # BOCPD run length mínimo estável
    max_forecast_flip_rate: float = 0.50   # instabilidade de previsão nas últimas 6 barras
    max_dev_ece_alert: float = 0.12        # alerta severo de calibração em DEV


def _binary_entropy_bits(p: float) -> float:
    p_c = min(max(float(p), 1e-9), 1.0 - 1e-9)
    return float(-(p_c * math.log2(p_c) + (1.0 - p_c) * math.log2(1.0 - p_c)))


def compute_causal_bocpd_series(
    returns: np.ndarray,
    *,
    cp_veto_threshold: float = 0.35,
    min_stable_run: int = 8,
) -> tuple[np.ndarray, np.ndarray]:
    """Executa BayesianOnlineChangePointDetector estritamente causal sobre retornos padronizados."""
    n = len(returns)
    cp_probs = np.zeros(n, dtype=np.float64)
    run_lengths = np.zeros(n, dtype=np.int32)
    detector = BayesianOnlineChangePointDetector(
        hazard_lambda=80.0,
        cp_veto_threshold=cp_veto_threshold,
        min_stable_run=min_stable_run,
    )
    mean = 0.0
    m2 = 0.0
    count = 0
    for i in range(n):
        r = float(returns[i]) if math.isfinite(float(returns[i])) else 0.0
        count += 1
        delta = r - mean
        mean += delta / count
        m2 += delta * (r - mean)
        std = math.sqrt(m2 / max(count - 1, 1)) if count > 5 else 1.0
        z = r / max(std, 1e-8)
        z = max(min(z, 6.0), -6.0)
        st = detector.update(z)
        cp_probs[i] = float(st.change_point_prob)
        run_lengths[i] = int(st.map_run_length)
    return cp_probs, run_lengths


def evaluate_uncertainty_abstention_filter(
    *,
    calibrated_probs: np.ndarray,
    returns: np.ndarray,
    dev_ece: float = 0.0,
    config: UncertaintyFilterConfig | None = None,
    cp_probs: np.ndarray | None = None,
    run_lengths: np.ndarray | None = None,
) -> dict[str, Any]:
    """Avalia incerteza, calibração, estabilidade de previsão e regime BOCPD (estritamente causal).

    Abstenção NUNCA é contabilizada como WIN.
    """
    cfg = config or UncertaintyFilterConfig()
    n = len(calibrated_probs)
    if cp_probs is None or run_lengths is None:
        cp_probs, run_lengths = compute_causal_bocpd_series(
            returns,
            cp_veto_threshold=cfg.cp_veto_threshold,
            min_stable_run=cfg.min_stable_run,
        )

    allow_mask = np.zeros(n, dtype=bool)
    reasons: list[list[str]] = [[] for _ in range(n)]
    reason_counts: dict[str, int] = {}

    signs = np.where(calibrated_probs >= 0.5, 1, -1)

    for i in range(n):
        p = float(calibrated_probs[i])
        bar_reasons: list[str] = []

        if not math.isfinite(p) or p <= 0.0 or p >= 1.0:
            bar_reasons.append("ABSTAIN_UNCERTAINTY_INVALID_PROB")
        else:
            margin = abs(p - 0.5)
            ent = _binary_entropy_bits(p)
            if margin < cfg.min_prob_margin:
                bar_reasons.append("ABSTAIN_UNCERTAINTY_LOW_MARGIN")
            if ent > cfg.max_binary_entropy:
                bar_reasons.append("ABSTAIN_UNCERTAINTY_HIGH_ENTROPY")

        if dev_ece > cfg.max_dev_ece_alert:
            bar_reasons.append("ABSTAIN_CALIBRATION_SEVERE_ECE_ALERT")

        if float(cp_probs[i]) >= cfg.cp_veto_threshold or int(run_lengths[i]) < cfg.min_stable_run:
            bar_reasons.append("ABSTAIN_REGIME_BOCPD_INSTABILITY")

        if i >= 6:
            window_signs = signs[i - 6 : i + 1]
            flips = int(np.sum(window_signs[1:] != window_signs[:-1]))
            flip_rate = flips / 6.0
            if flip_rate > cfg.max_forecast_flip_rate:
                bar_reasons.append("ABSTAIN_FORECAST_INSTABILITY")

        if bar_reasons:
            reasons[i].extend(bar_reasons)
            for code in bar_reasons:
                reason_counts[code] = reason_counts.get(code, 0) + 1
        else:
            allow_mask[i] = True

    return {
        "allow_mask": allow_mask,
        "reasons": reasons,
        "reason_counts": reason_counts,
        "cp_probs": cp_probs,
        "run_lengths": run_lengths,
    }


# ---------------------------------------------------------------------------
# Classificação formal (Seção 6)
# ---------------------------------------------------------------------------

def classify_selective_improvement(
    *,
    signals_emitted: int,
    coverage: float,
    delta_hit_rate: float,
    delta_ci_lcb: float,
    delta_ci_ucb: float,
    bh_fdr_rejected: bool,
    fold_deltas: Sequence[float],
    asset_deltas: Mapping[str, float],
    regime_deltas: Mapping[str, float],
    zero_leakage_verified: bool,
    min_signals: int = 100,
) -> dict[str, Any]:
    """Classifica rigorosamente uma melhoria candidata segundo os 8 critérios da Seção 6."""
    criteria = {
        "hit_rate_improved": bool(delta_hit_rate > 0.0),
        "ci_lcb_supports_improvement": bool(delta_ci_lcb > 0.0),
        "coverage_explicitly_reported": bool(math.isfinite(coverage) and coverage > 0.0),
        "reproduces_in_independent_periods": bool(
            len(fold_deltas) >= 2
            and sum(1 for d in fold_deltas if d > 0.0) >= max(2, math.ceil(len(fold_deltas) * 0.6))
        ),
        "not_single_asset_dependent": bool(
            sum(1 for d in asset_deltas.values() if d > 0.0) >= 2
        ),
        "not_single_regime_dependent": bool(
            sum(1 for d in regime_deltas.values() if d > 0.0) >= 2
        ),
        "zero_temporal_leakage": bool(zero_leakage_verified),
        "survives_bh_fdr": bool(bh_fdr_rejected),
    }

    if not zero_leakage_verified:
        classification = "REPROVADA"
        rationale = "Vazamento temporal detectado; resultado automaticamente reprovado."
    elif signals_emitted < min_signals or len(fold_deltas) < 2:
        classification = "INCONCLUSIVA"
        rationale = (
            f"Amostra insuficiente (signals_emitted={signals_emitted} < {min_signals} "
            f"ou períodos independentes={len(fold_deltas)} < 2)."
        )
    elif delta_ci_ucb < 0.0:
        classification = "REPROVADA"
        rationale = (
            f"Degradação estatisticamente significativa vs baseline "
            f"(delta={delta_hit_rate:+.4f}, UCB95={delta_ci_ucb:+.4f} < 0)."
        )
    elif all(criteria.values()):
        classification = "COMPROVADA"
        rationale = "Todos os 8 critérios científicos da Seção 6 foram satisfeitos simultaneamente."
    else:
        classification = "NÃO COMPROVADA"
        failed = [k for k, ok in criteria.items() if not ok]
        rationale = "Critérios não satisfeitos: " + ", ".join(failed)

    assert classification in CLASSIFICATION_VALUES
    return {
        "classification": classification,
        "criteria": criteria,
        "rationale": rationale,
    }


def classify_economic_viability(
    *,
    ev_lcb_95_observed_bps: float,
    net_ev_observed_bps: float,
    signals_emitted: int,
    min_signals: int = 100,
) -> dict[str, Any]:
    """Avaliação econômica separada da precisão direcional.

    Exige EV_LCB_95 > 0 após custos observados e nunca trata custos desconhecidos
    (slippage, latência, impacto de mercado) como zero.
    """
    if signals_emitted < min_signals or not math.isfinite(ev_lcb_95_observed_bps):
        verdict = "INCONCLUSIVA"
        approved = False
    elif ev_lcb_95_observed_bps > 0.0:
        verdict = "POSITIVO_APENAS_SOB_CUSTOS_OBSERVADOS_PENDENTE_CUSTOS_UNKNOWN"
        approved = False
    else:
        verdict = "REPROVADA_ECONOMICAMENTE"
        approved = False

    return {
        "economic_verdict": verdict,
        "economically_approved": approved,
        "net_ev_observed_bps": round(float(net_ev_observed_bps), 4) if math.isfinite(net_ev_observed_bps) else None,
        "ev_lcb_95_observed_bps": round(float(ev_lcb_95_observed_bps), 4) if math.isfinite(ev_lcb_95_observed_bps) else None,
        "unobserved_costs": dict(UNOBSERVED_COSTS_TAXONOMY),
        "unknown_costs_treated_as_zero": False,
        "operational_decision": DECISION,
    }


# ---------------------------------------------------------------------------
# Baseline congelado causal + Walk-Forward com Purge & Embargo + Métricas Pareadas
# ---------------------------------------------------------------------------

def _fit_ridge_logistic_dev(
    X_dev: np.ndarray,
    y_dev: np.ndarray,
    *,
    l2_reg: float = 10.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Modelo baseline linear-logístico causal congelado (fit exclusivo em DEV)."""
    mu = np.nanmean(X_dev, axis=0)
    mu = np.where(np.isfinite(mu), mu, 0.0)
    sd = np.nanstd(X_dev, axis=0)
    sd = np.where(np.isfinite(sd) & (sd > 1e-8), sd, 1.0)
    Xs = np.clip(np.nan_to_num((X_dev - mu) / sd, nan=0.0, posinf=0.0, neginf=0.0), -5.0, 5.0)
    y_pm = np.where(y_dev > 0.5, 1.0, -1.0)

    d = Xs.shape[1]
    XtX = Xs.T @ Xs + l2_reg * np.eye(d, dtype=np.float64)
    Xty = Xs.T @ y_pm
    w = np.linalg.solve(XtX, Xty)
    b = float(np.mean(y_pm))
    return mu, sd, w, b


def _predict_ridge_prob(
    X: np.ndarray,
    mu: np.ndarray,
    sd: np.ndarray,
    w: np.ndarray,
    b: float,
) -> np.ndarray:
    Xs = np.clip(np.nan_to_num((X - mu) / sd, nan=0.0, posinf=0.0, neginf=0.0), -5.0, 5.0)
    logits = np.clip(Xs @ w + b, -12.0, 12.0)
    return 1.0 / (1.0 + np.exp(-logits))


def build_purged_walk_forward_folds(
    n_samples: int,
    *,
    n_folds: int = 5,
    purge_bars: int = 1,
    embargo_bars: int = 12,
    min_dev_bars: int = 300,
) -> list[dict[str, int]]:
    """Constrói folds walk-forward expansivos com purge e embargo explícitos (zero overlap)."""
    if n_samples < min_dev_bars + purge_bars + embargo_bars + n_folds * 40:
        n_folds = max(2, min(n_folds, (n_samples - min_dev_bars) // 80))
    usable_oos = n_samples - min_dev_bars
    if usable_oos <= (purge_bars + embargo_bars + 20) * 2:
        return []

    fold_len = usable_oos // n_folds
    folds: list[dict[str, int]] = []
    for k in range(n_folds):
        oos_start = min_dev_bars + k * fold_len
        oos_end = min_dev_bars + (k + 1) * fold_len if k < n_folds - 1 else n_samples
        dev_end = oos_start - purge_bars - embargo_bars
        if dev_end < 100 or (oos_end - oos_start) < 20:
            continue
        assert dev_end + purge_bars + embargo_bars <= oos_start
        folds.append(
            {
                "fold_id": k,
                "dev_start": 0,
                "dev_end": int(dev_end),
                "purge_start": int(dev_end),
                "purge_end": int(dev_end + purge_bars),
                "embargo_start": int(dev_end + purge_bars),
                "embargo_end": int(oos_start),
                "oos_start": int(oos_start),
                "oos_end": int(oos_end),
            }
        )
    return folds


def _extract_causal_core_matrix(
    open_ts: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    *,
    bar_ms: int,
) -> tuple[np.ndarray, list[str]]:
    """Reutiliza compute_causal_edge_features para construir matriz de features do baseline."""
    feats = compute_causal_edge_features(
        open_ts.astype(np.int64),
        open_.astype(np.float64),
        high.astype(np.float64),
        low.astype(np.float64),
        close.astype(np.float64),
        bar_ms=bar_ms,
    )
    n = len(close)
    names: list[str] = []
    cols: list[np.ndarray] = []
    for k in sorted(feats.keys()):
        arr = feats[k]
        if isinstance(arr, np.ndarray) and arr.ndim == 1 and len(arr) == n and np.issubdtype(arr.dtype, np.number):
            names.append(k)
            cols.append(np.nan_to_num(arr.astype(np.float64), nan=0.0, posinf=0.0, neginf=0.0))
    if not cols:
        raise ValueError("compute_causal_edge_features não retornou colunas numéricas válidas.")
    return np.column_stack(cols), names


def verify_filter_temporal_causality(
    open_ts: np.ndarray,
    close_ts: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    *,
    bar_ms: int = 300_000,
    cutoff_idx: int = 180,
) -> dict[str, Any]:
    """Verifica invariância a perturbação futura (MAX_ABS_DIFF == 0.0) nos filtros A, B e C."""
    n = len(close)
    if n <= cutoff_idx + 20:
        cutoff_idx = max(80, n // 2)

    o2 = open_.copy()
    h2 = high.copy()
    l2 = low.copy()
    c2 = close.copy()
    v2 = volume.copy()
    c2[cutoff_idx + 1 :] *= 1.35
    o2[cutoff_idx + 1 :] *= 1.35
    h2[cutoff_idx + 1 :] *= 1.40
    l2[cutoff_idx + 1 :] *= 1.30
    v2[cutoff_idx + 1 :] *= 5.0

    q1 = evaluate_data_quality_filter(
        open_ts=open_ts, close_ts=close_ts, open_=open_, high=high, low=low, close=close, volume=volume,
        config=DataQualityFilterConfig(expected_bar_ms=bar_ms),
    )
    q2 = evaluate_data_quality_filter(
        open_ts=open_ts, close_ts=close_ts, open_=o2, high=h2, low=l2, close=c2, volume=v2,
        config=DataQualityFilterConfig(expected_bar_ms=bar_ms),
    )
    q_diff = float(np.max(np.abs(q1["valid_mask"][: cutoff_idx + 1].astype(float) - q2["valid_mask"][: cutoff_idx + 1].astype(float))))

    cand = np.ones(n, dtype=np.int8)
    s1 = evaluate_structural_concordance_filter(close=close, high=high, low=low, candidate_direction=cand)
    s2 = evaluate_structural_concordance_filter(close=c2, high=h2, low=l2, candidate_direction=cand)
    s_diff = float(np.max(np.abs(s1["allow_mask"][: cutoff_idx + 1].astype(float) - s2["allow_mask"][: cutoff_idx + 1].astype(float))))

    ret1 = np.zeros(n, dtype=np.float64)
    ret1[1:] = np.log(np.maximum(close[1:], 1e-12) / np.maximum(close[:-1], 1e-12))
    ret2 = np.zeros(n, dtype=np.float64)
    ret2[1:] = np.log(np.maximum(c2[1:], 1e-12) / np.maximum(c2[:-1], 1e-12))
    probs = np.full(n, 0.56, dtype=np.float64)
    u1 = evaluate_uncertainty_abstention_filter(calibrated_probs=probs, returns=ret1)
    u2 = evaluate_uncertainty_abstention_filter(calibrated_probs=probs, returns=ret2)
    u_diff = float(np.max(np.abs(u1["cp_probs"][: cutoff_idx + 1] - u2["cp_probs"][: cutoff_idx + 1])))

    f1, _ = _extract_causal_core_matrix(open_ts, open_, high, low, close, bar_ms=bar_ms)
    f2, _ = _extract_causal_core_matrix(open_ts, o2, h2, l2, c2, bar_ms=bar_ms)
    f_diff = float(np.max(np.abs(f1[: cutoff_idx + 1] - f2[: cutoff_idx + 1])))

    max_diff = max(q_diff, s_diff, u_diff, f_diff)
    return {
        "max_abs_diff": max_diff,
        "quality_diff": q_diff,
        "structure_diff": s_diff,
        "uncertainty_bocpd_diff": u_diff,
        "core_features_diff": f_diff,
        "zero_leakage_verified": bool(max_diff == 0.0),
    }


def _classify_causal_regime_labels(close: np.ndarray, high: np.ndarray, low: np.ndarray) -> np.ndarray:
    """Classifica cada barra em regime causal simplificado (TREND / RANGE / HIGH_VOL / TRANSITION)."""
    n = len(close)
    labels = np.full(n, "RANGE", dtype=object)
    ret = np.zeros(n, dtype=np.float64)
    ret[1:] = np.log(np.maximum(close[1:], 1e-12) / np.maximum(close[:-1], 1e-12))
    ema9 = _causal_ema(close, 9)
    ema21 = _causal_ema(close, 21)

    for i in range(30, n):
        vol_recent = float(np.std(ret[i - 19 : i + 1]))
        vol_long = float(np.std(ret[max(0, i - 99) : i + 1]))
        vol_ratio = vol_recent / max(vol_long, 1e-8)
        trend_sep = abs(ema9[i] - ema21[i]) / max(abs(close[i]), 1e-12)
        if vol_ratio > 1.55:
            labels[i] = "HIGH_VOL"
        elif trend_sep > 0.0022:
            labels[i] = "TREND"
        elif vol_ratio > 1.20:
            labels[i] = "TRANSITION"
        else:
            labels[i] = "RANGE"
    return labels


def _paired_block_bootstrap_delta(
    base_hit_vec: np.ndarray,
    cand_hit_vec: np.ndarray,
    *,
    block_len: int = 20,
    n_boot: int = 600,
    seed: int = 20261227,
) -> dict[str, float]:
    """Bootstrap em blocos pareado da diferença de taxa de acerto (candidato - baseline).

    base_hit_vec e cand_hit_vec contêm 1.0 (WIN), 0.0 (LOSS) ou NaN (abstenção/tie/não resolvido)
    alinhados no mesmo índice temporal OOS.
    """
    n = len(base_hit_vec)
    base_valid = np.isfinite(base_hit_vec)
    cand_valid = np.isfinite(cand_hit_vec)
    if np.sum(base_valid) < 5 or np.sum(cand_valid) < 5:
        return {"delta": math.nan, "lcb": math.nan, "ucb": math.nan, "p_value": 1.0}

    base_hr = float(np.mean(base_hit_vec[base_valid]))
    cand_hr = float(np.mean(cand_hit_vec[cand_valid]))
    obs_delta = cand_hr - base_hr

    rng = np.random.default_rng(seed)
    bl = max(1, min(block_len, n // 4 if n >= 8 else 1))
    n_blocks = int(math.ceil(n / bl))
    max_start = max(1, n - bl + 1)

    deltas: list[float] = []
    for _ in range(n_boot):
        starts = rng.integers(0, max_start, size=n_blocks)
        idx = np.concatenate([np.arange(s, s + bl) for s in starts])[:n]
        b_sub = base_hit_vec[idx]
        c_sub = cand_hit_vec[idx]
        b_ok = np.isfinite(b_sub)
        c_ok = np.isfinite(c_sub)
        if np.sum(b_ok) >= 3 and np.sum(c_ok) >= 3:
            deltas.append(float(np.mean(c_sub[c_ok]) - np.mean(b_sub[b_ok])))

    if len(deltas) < 20:
        return {"delta": obs_delta, "lcb": math.nan, "ucb": math.nan, "p_value": 1.0}

    arr = np.asarray(deltas, dtype=np.float64)
    lcb = float(np.percentile(arr, 2.5))
    ucb = float(np.percentile(arr, 97.5))
    p_one_sided = float((np.sum(arr <= 0.0) + 1.0) / (len(arr) + 1.0))
    return {"delta": obs_delta, "lcb": lcb, "ucb": ucb, "p_value": p_one_sided}


def _summarize_config_metrics(
    *,
    emitted_mask: np.ndarray,
    wins_mask: np.ndarray,
    losses_mask: np.ndarray,
    ties_mask: np.ndarray,
    unresolved_mask: np.ndarray,
    gross_ev_bps: np.ndarray,
    net_ev_bps: np.ndarray,
    seed: int = 20261227,
) -> dict[str, Any]:
    """Computa métricas obrigatórias da Seção 4 sem nunca contar abstenção ou TIE como WIN."""
    total_opp = int(len(emitted_mask))
    emitted = int(np.sum(emitted_mask))
    abstentions = int(total_opp - emitted)

    w = int(np.sum(emitted_mask & wins_mask))
    l = int(np.sum(emitted_mask & losses_mask))
    t = int(np.sum(emitted_mask & ties_mask))
    u = int(np.sum(emitted_mask & unresolved_mask))
    decided = w + l
    coverage = emitted / total_opp if total_opp > 0 else 0.0
    hit_rate = w / decided if decided > 0 else math.nan
    win_rate_incl_ties = w / (decided + t) if (decided + t) > 0 else math.nan

    if decided >= 10:
        hit_series = np.where(wins_mask[emitted_mask & (wins_mask | losses_mask)], 1.0, 0.0)
        hr_ci = moving_block_bootstrap_ci(hit_series, block_len=min(20, max(2, decided // 10)), n_boot=600, seed=seed)
    else:
        hr_ci = {"mean": hit_rate, "lcb_95": math.nan, "ucb_95": math.nan}

    emitted_resolved = emitted_mask & ~unresolved_mask
    if int(np.sum(emitted_resolved)) >= 10:
        g_arr = gross_ev_bps[emitted_resolved]
        n_arr = net_ev_bps[emitted_resolved]
        g_mean = float(np.mean(g_arr))
        n_ci = moving_block_bootstrap_ci(n_arr, block_len=min(20, max(2, len(n_arr) // 10)), n_boot=600, seed=seed + 1)
        n_mean = float(n_ci["mean"])
        n_lcb = float(n_ci["lcb_95"])
        n_ucb = float(n_ci["ucb_95"])
    else:
        g_mean = math.nan
        n_mean = math.nan
        n_lcb = math.nan
        n_ucb = math.nan

    return {
        "total_opportunities": total_opp,
        "signals_emitted": emitted,
        "abstentions": abstentions,
        "wins": w,
        "losses": l,
        "ties": t,
        "unresolved": u,
        "hit_rate": round(hit_rate, 6) if math.isfinite(hit_rate) else None,
        "win_rate_incl_ties": round(win_rate_incl_ties, 6) if math.isfinite(win_rate_incl_ties) else None,
        "coverage": round(coverage, 6),
        "hit_rate_ci_95": {
            "lcb": round(float(hr_ci["lcb_95"]), 6) if math.isfinite(float(hr_ci["lcb_95"])) else None,
            "ucb": round(float(hr_ci["ucb_95"]), 6) if math.isfinite(float(hr_ci["ucb_95"])) else None,
        },
        "gross_ev_bps": round(g_mean, 4) if math.isfinite(g_mean) else None,
        "net_ev_observed_bps": round(n_mean, 4) if math.isfinite(n_mean) else None,
        "ev_ci_95_observed_bps": {
            "lcb": round(n_lcb, 4) if math.isfinite(n_lcb) else None,
            "ucb": round(n_ucb, 4) if math.isfinite(n_ucb) else None,
        },
        "unobserved_costs": dict(UNOBSERVED_COSTS_TAXONOMY),
    }


def evaluate_series_five_configurations(
    *,
    symbol: str,
    timeframe: str,
    bar_ms: int,
    open_ts: np.ndarray,
    close_ts: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    spread_bps: np.ndarray | None = None,
    funding_rate_bps: np.ndarray | None = None,
    book_missing: np.ndarray | None = None,
    book_stale: np.ndarray | None = None,
    observation_age_ms: np.ndarray | None = None,
    effective_obs_lag_ms: np.ndarray | None = None,
    bar_invalid_event_count: np.ndarray | None = None,
    bar_future_rejected_count: np.ndarray | None = None,
    horizon_bars: int = 1,
    fee_rt_bps: float = DEFAULT_TAKER_FEE_RT_BPS,
    n_folds: int = 5,
    seed: int = 20261227,
) -> dict[str, Any]:
    """Executa o experimento pareado obrigatório de 5 configurações em uma série (ativo x timeframe)."""
    n = len(close)
    X_core, _core_names = _extract_causal_core_matrix(open_ts, open_, high, low, close, bar_ms=bar_ms)

    future_ret = np.full(n, np.nan, dtype=np.float64)
    if n > horizon_bars:
        future_ret[:-horizon_bars] = (close[horizon_bars:] - close[:-horizon_bars]) / np.maximum(
            close[:-horizon_bars], 1e-12
        )

    past_ret = np.zeros(n, dtype=np.float64)
    past_ret[1:] = np.log(np.maximum(close[1:], 1e-12) / np.maximum(close[:-1], 1e-12))

    embargo_bars = max(horizon_bars * 2, 12)
    folds = build_purged_walk_forward_folds(
        n,
        n_folds=n_folds,
        purge_bars=horizon_bars,
        embargo_bars=embargo_bars,
        min_dev_bars=max(240, n // 4),
    )
    if not folds:
        return {"symbol": symbol, "timeframe": timeframe, "error": "INSUFFICIENT_BARS_FOR_WALKFORWARD"}

    q_res = evaluate_data_quality_filter(
        open_ts=open_ts,
        close_ts=close_ts,
        open_=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
        config=DataQualityFilterConfig(expected_bar_ms=bar_ms),
        book_missing=book_missing,
        book_stale=book_stale,
        observation_age_ms=observation_age_ms,
        effective_obs_lag_ms=effective_obs_lag_ms,
        bar_invalid_event_count=bar_invalid_event_count,
        bar_future_rejected_count=bar_future_rejected_count,
        spread_bps=spread_bps,
    )

    cp_probs, run_lengths = compute_causal_bocpd_series(past_ret)
    regimes = _classify_causal_regime_labels(close, high, low)

    oos_indices_list: list[np.ndarray] = []
    oos_fold_ids_list: list[np.ndarray] = []
    oos_raw_probs_list: list[np.ndarray] = []
    oos_cal_probs_list: list[np.ndarray] = []
    oos_dev_eces: list[float] = []

    for fold in folds:
        d0, d1 = fold["dev_start"], fold["dev_end"]
        o0, o1 = fold["oos_start"], fold["oos_end"]

        valid_dev = np.isfinite(future_ret[d0:d1]) & (future_ret[d0:d1] != 0.0)
        if int(np.sum(valid_dev)) < 60:
            continue

        X_dev_all = X_core[d0:d1][valid_dev]
        y_dev_all = (future_ret[d0:d1][valid_dev] > 0.0).astype(np.float64)

        cal_split = int(len(y_dev_all) * 0.80)
        if cal_split < 40 or (len(y_dev_all) - cal_split) < 20:
            continue

        mu, sd, w, b = _fit_ridge_logistic_dev(X_dev_all[:cal_split], y_dev_all[:cal_split])
        p_dev_cal_raw = _predict_ridge_prob(X_dev_all[cal_split:], mu, sd, w, b)
        y_dev_cal = y_dev_all[cal_split:]

        calibrator = StratifiedPlattCalibrator(min_stratum_samples=20)
        calibrator.fit(p_dev_cal_raw, y_dev_cal.astype(int), np.full(len(y_dev_cal), "ALL"))
        p_dev_calibrated = calibrator.predict(p_dev_cal_raw, np.full(len(y_dev_cal), "ALL"))
        diag = calibration_diagnostics(p_dev_calibrated, y_dev_cal.astype(int))
        dev_ece = float(diag.get("ece") or 0.0) if isinstance(diag, dict) else 0.0
        oos_dev_eces.append(dev_ece)

        p_oos_raw = _predict_ridge_prob(X_core[o0:o1], mu, sd, w, b)
        p_oos_cal = calibrator.predict(p_oos_raw, np.full(o1 - o0, "ALL"))

        oos_indices_list.append(np.arange(o0, o1, dtype=np.int64))
        oos_fold_ids_list.append(np.full(o1 - o0, fold["fold_id"], dtype=np.int32))
        oos_raw_probs_list.append(p_oos_raw)
        oos_cal_probs_list.append(p_oos_cal)

    if not oos_indices_list:
        return {"symbol": symbol, "timeframe": timeframe, "error": "NO_VALID_OOS_FOLDS"}

    oos_idx = np.concatenate(oos_indices_list)
    oos_fold_ids = np.concatenate(oos_fold_ids_list)
    oos_raw_p = np.concatenate(oos_raw_probs_list)
    oos_cal_p = np.concatenate(oos_cal_probs_list)
    mean_dev_ece = float(np.mean(oos_dev_eces)) if oos_dev_eces else 0.0

    cand_dir_full = np.zeros(n, dtype=np.int8)
    cand_dir_full[oos_idx] = np.where(oos_raw_p >= 0.5, 1, -1).astype(np.int8)
    cand_dir_oos = cand_dir_full[oos_idx]

    struct_res = evaluate_structural_concordance_filter(
        close=close,
        high=high,
        low=low,
        candidate_direction=cand_dir_full,
        htf_factor=4,
        min_orthogonal_votes=2,
    )

    unc_res = evaluate_uncertainty_abstention_filter(
        calibrated_probs=oos_cal_p,
        returns=past_ret[oos_idx],
        dev_ece=mean_dev_ece,
        cp_probs=cp_probs[oos_idx],
        run_lengths=run_lengths[oos_idx],
    )

    fut_oos = future_ret[oos_idx]
    unresolved_mask = ~np.isfinite(fut_oos)
    ties_mask = (~unresolved_mask) & (np.abs(fut_oos) <= 1e-12)
    wins_mask = (~unresolved_mask) & (~ties_mask) & ((cand_dir_oos * fut_oos) > 0.0)
    losses_mask = (~unresolved_mask) & (~ties_mask) & ((cand_dir_oos * fut_oos) < 0.0)

    gross_ev_bps = np.where(unresolved_mask, np.nan, cand_dir_oos * fut_oos * 10_000.0)
    if spread_bps is not None:
        sp_oos = np.nan_to_num(spread_bps[oos_idx].astype(np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    else:
        sp_oos = np.zeros(len(oos_idx), dtype=np.float64)
    horizon_hours = (bar_ms * horizon_bars) / 3_600_000.0
    if funding_rate_bps is not None:
        fund_oos = np.abs(np.nan_to_num(funding_rate_bps[oos_idx].astype(np.float64), nan=0.0)) * (horizon_hours / 8.0)
    else:
        fund_oos = np.zeros(len(oos_idx), dtype=np.float64)
    observed_cost_bps = sp_oos + fee_rt_bps + fund_oos
    net_ev_bps = gross_ev_bps - observed_cost_bps

    m_base = np.ones(len(oos_idx), dtype=bool)
    m_qual = q_res["valid_mask"][oos_idx]
    m_unc = unc_res["allow_mask"]
    m_struct = struct_res["allow_mask"][oos_idx]
    m_comb = m_qual & m_unc & m_struct

    config_masks = {
        "C0_BASELINE": m_base,
        "C1_QUALITY": m_qual,
        "C2_UNCERTAINTY": m_unc,
        "C3_STRUCTURAL": m_struct,
        "C4_COMBINED": m_comb,
    }

    def _hit_vec(mask: np.ndarray) -> np.ndarray:
        v = np.full(len(oos_idx), np.nan, dtype=np.float64)
        v[mask & wins_mask] = 1.0
        v[mask & losses_mask] = 0.0
        return v

    base_hv = _hit_vec(m_base)
    regimes_oos = regimes[oos_idx]

    configs_out: dict[str, Any] = {}
    cand_names = ["C1_QUALITY", "C2_UNCERTAINTY", "C3_STRUCTURAL", "C4_COMBINED"]
    raw_pvals: list[float] = []

    for cname, mask in config_masks.items():
        summary = _summarize_config_metrics(
            emitted_mask=mask,
            wins_mask=wins_mask,
            losses_mask=losses_mask,
            ties_mask=ties_mask,
            unresolved_mask=unresolved_mask,
            gross_ev_bps=gross_ev_bps,
            net_ev_bps=net_ev_bps,
            seed=seed,
        )
        hv = _hit_vec(mask)
        if cname == "C0_BASELINE":
            summary["paired_vs_baseline"] = {"delta": 0.0, "lcb": 0.0, "ucb": 0.0, "p_value": 1.0}
        else:
            paired = _paired_block_bootstrap_delta(base_hv, hv, seed=seed)
            summary["paired_vs_baseline"] = {
                "delta": round(paired["delta"], 6) if math.isfinite(paired["delta"]) else None,
                "lcb": round(paired["lcb"], 6) if math.isfinite(paired["lcb"]) else None,
                "ucb": round(paired["ucb"], 6) if math.isfinite(paired["ucb"]) else None,
                "p_value": round(paired["p_value"], 6),
            }
            raw_pvals.append(paired["p_value"])

        fold_stats: dict[str, Any] = {}
        for fid in sorted(set(int(x) for x in oos_fold_ids)):
            fmask = oos_fold_ids == fid
            fm = mask & fmask
            bm = m_base & fmask
            fw = int(np.sum(fm & wins_mask))
            fl = int(np.sum(fm & losses_mask))
            bw = int(np.sum(bm & wins_mask))
            bl = int(np.sum(bm & losses_mask))
            f_hr = fw / (fw + fl) if (fw + fl) > 0 else None
            b_hr = bw / (bw + bl) if (bw + bl) > 0 else None
            fold_stats[f"fold_{fid}"] = {
                "signals": int(np.sum(fm)),
                "wins": fw,
                "losses": fl,
                "hit_rate": round(f_hr, 6) if f_hr is not None else None,
                "delta_vs_baseline": round(f_hr - b_hr, 6) if (f_hr is not None and b_hr is not None) else None,
            }
        summary["by_fold"] = fold_stats

        regime_stats: dict[str, Any] = {}
        for reg in ("TREND", "RANGE", "HIGH_VOL", "TRANSITION"):
            rmask = regimes_oos == reg
            rm = mask & rmask
            bm = m_base & rmask
            rw = int(np.sum(rm & wins_mask))
            rl = int(np.sum(rm & losses_mask))
            bw = int(np.sum(bm & wins_mask))
            bl = int(np.sum(bm & losses_mask))
            r_hr = rw / (rw + rl) if (rw + rl) > 0 else None
            b_hr = bw / (bw + bl) if (bw + bl) > 0 else None
            regime_stats[reg] = {
                "opportunities": int(np.sum(rmask)),
                "signals": int(np.sum(rm)),
                "wins": rw,
                "losses": rl,
                "hit_rate": round(r_hr, 6) if r_hr is not None else None,
                "delta_vs_baseline": round(r_hr - b_hr, 6) if (r_hr is not None and b_hr is not None) else None,
            }
        summary["by_regime"] = regime_stats
        configs_out[cname] = summary

    bh_rej, bonf_rej = apply_bh_fdr_and_bonferroni(raw_pvals, alpha=0.05)
    for idx_c, cname in enumerate(cand_names):
        configs_out[cname]["paired_vs_baseline"]["bh_fdr_rejected"] = bool(bh_rej[idx_c])
        configs_out[cname]["paired_vs_baseline"]["bonferroni_rejected"] = bool(bonf_rej[idx_c])

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "bar_ms": bar_ms,
        "horizon_bars": horizon_bars,
        "n_bars_total": n,
        "n_oos_opportunities": int(len(oos_idx)),
        "n_folds": len(oos_indices_list),
        "purge_bars": horizon_bars,
        "embargo_bars": embargo_bars,
        "mean_dev_ece": round(mean_dev_ece, 6),
        "observed_mean_spread_bps": round(float(np.mean(sp_oos)), 5),
        "observed_fee_rt_bps": fee_rt_bps,
        "abstention_reasons": {
            "quality": q_res["reason_counts"],
            "uncertainty": unc_res["reason_counts"],
            "structural": struct_res["reason_counts"],
        },
        "configs": configs_out,
        "_oos_arrays": {
            "fold_ids": oos_fold_ids,
            "regimes": regimes_oos,
            "wins": wins_mask,
            "losses": losses_mask,
            "ties": ties_mask,
            "unresolved": unresolved_mask,
            "gross_ev_bps": gross_ev_bps,
            "net_ev_bps": net_ev_bps,
            "masks": config_masks,
        },
    }


# ---------------------------------------------------------------------------
# Carregador real offline (90 dias Binance Vision UM Futures, fora do holdout)
# ---------------------------------------------------------------------------

def load_real_90d_futures_symbol(
    symbol: str,
    *,
    dirs: Sequence[str] = (
        "/workspace/gb123-front-x-data/reconstructed",
        "/workspace/gb124-front-y-data/reconstructed",
    ),
) -> dict[str, np.ndarray]:
    """Carrega até 90 dias reais de barras M1 + bookTicker L1 + funding da Binance Vision UM Futures."""
    sym_low = symbol.lower()
    by_day: dict[str, str] = {}
    for d in dirs:
        for path in glob.glob(f"{d}/{sym_low}_*_v2.npz"):
            name = pathlib.Path(path).name
            by_day[name] = path

    if not by_day:
        raise FileNotFoundError(f"Nenhum arquivo *_v2.npz encontrado para {symbol} em {dirs}")

    ordered_files = [by_day[k] for k in sorted(by_day.keys())]
    keys = [
        "open_ts",
        "close_ts",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "spread_bps",
        "funding_rate_bps",
        "book_missing",
        "book_stale",
        "observation_age_ms",
        "effective_obs_lag_ms",
        "bar_invalid_event_count",
        "bar_future_rejected_count",
    ]
    buckets: dict[str, list[np.ndarray]] = {k: [] for k in keys}
    for fpath in ordered_files:
        with np.load(fpath, allow_pickle=False) as z:
            for k in keys:
                if k in z:
                    buckets[k].append(z[k])

    out = {k: np.concatenate(v) for k, v in buckets.items() if v}
    order = np.argsort(out["open_ts"], kind="mergesort")
    for k in out:
        out[k] = out[k][order]
    return out


def _aggregate_real_futures_to_timeframe(
    m1: Mapping[str, np.ndarray],
    tf_bars: int,
) -> dict[str, np.ndarray]:
    """Agrega barras M1 + flags de qualidade L1 para timeframe superior de forma estritamente causal."""
    if tf_bars == 1:
        return {k: v.copy() for k, v in m1.items()}

    n_full = (len(m1["close"]) // tf_bars) * tf_bars
    if n_full == 0:
        raise ValueError(f"Série muito curta para agregação tf_bars={tf_bars}")

    def _r(arr: np.ndarray) -> np.ndarray:
        return arr[:n_full].reshape(-1, tf_bars)

    return {
        "open_ts": _r(m1["open_ts"])[:, 0],
        "close_ts": _r(m1["close_ts"])[:, -1],
        "open": _r(m1["open"])[:, 0],
        "high": np.max(_r(m1["high"]), axis=1),
        "low": np.min(_r(m1["low"]), axis=1),
        "close": _r(m1["close"])[:, -1],
        "volume": np.sum(_r(m1["volume"]), axis=1),
        "spread_bps": np.where(
            np.any(np.isfinite(_r(m1["spread_bps"])), axis=1),
            np.nanmean(np.where(np.isfinite(_r(m1["spread_bps"])), _r(m1["spread_bps"]), np.nan), axis=1)
            if False else np.divide(
                np.nansum(_r(m1["spread_bps"]), axis=1),
                np.maximum(np.sum(np.isfinite(_r(m1["spread_bps"])), axis=1), 1),
            ),
            np.nan,
        ),
        "funding_rate_bps": np.where(
            np.any(np.isfinite(_r(m1["funding_rate_bps"])), axis=1),
            np.divide(
                np.nansum(_r(m1["funding_rate_bps"]), axis=1),
                np.maximum(np.sum(np.isfinite(_r(m1["funding_rate_bps"])), axis=1), 1),
            ),
            0.0,
        ),
        "book_missing": np.any(_r(m1["book_missing"]), axis=1),
        "book_stale": np.any(_r(m1["book_stale"]), axis=1),
        "observation_age_ms": np.where(
            np.any(np.isfinite(_r(m1["observation_age_ms"])), axis=1),
            np.max(np.where(np.isfinite(_r(m1["observation_age_ms"])), _r(m1["observation_age_ms"]), -np.inf), axis=1),
            np.nan,
        ),
        "effective_obs_lag_ms": np.where(
            np.any(np.isfinite(_r(m1["effective_obs_lag_ms"])), axis=1),
            np.max(np.where(np.isfinite(_r(m1["effective_obs_lag_ms"])), _r(m1["effective_obs_lag_ms"]), -np.inf), axis=1),
            np.nan,
        ),
        "bar_invalid_event_count": np.sum(_r(m1["bar_invalid_event_count"]), axis=1),
        "bar_future_rejected_count": np.sum(_r(m1["bar_future_rejected_count"]), axis=1),
    }


def run_full_front_ae_experiment(
    *,
    symbols: Sequence[str] = ("BTCUSDT", "ETHUSDT", "SOLUSDT"),
    timeframes: Mapping[str, int] | None = None,
    n_folds: int = 5,
    seed: int = 20261227,
) -> dict[str, Any]:
    """Executa a auditoria completa da Frente AE sobre dados reais offline de 90 dias."""
    t0 = time.monotonic()
    tf_map = dict(timeframes) if timeframes is not None else {"M5": 5, "M15": 15, "H1": 60}

    per_cell: dict[str, Any] = {}
    causality_checks: dict[str, Any] = {}

    config_names = ("C0_BASELINE", "C1_QUALITY", "C2_UNCERTAINTY", "C3_STRUCTURAL", "C4_COMBINED")
    global_buckets: dict[str, list[np.ndarray]] = {
        "wins": [],
        "losses": [],
        "ties": [],
        "unresolved": [],
        "gross_ev_bps": [],
        "net_ev_bps": [],
        "fold_ids": [],
        "regimes": [],
        "assets": [],
        "timeframes": [],
    }
    global_masks: dict[str, list[np.ndarray]] = {c: [] for c in config_names}
    abstention_totals: dict[str, dict[str, int]] = {"quality": {}, "uncertainty": {}, "structural": {}}

    for sym in symbols:
        m1 = load_real_90d_futures_symbol(sym)
        for tf_name, tf_bars in tf_map.items():
            agg = _aggregate_real_futures_to_timeframe(m1, tf_bars)
            bar_ms = 60_000 * tf_bars

            n_check = min(400, len(agg["close"]))
            causality_checks[f"{sym}_{tf_name}"] = verify_filter_temporal_causality(
                agg["open_ts"][:n_check],
                agg["close_ts"][:n_check],
                agg["open"][:n_check],
                agg["high"][:n_check],
                agg["low"][:n_check],
                agg["close"][:n_check],
                agg["volume"][:n_check],
                bar_ms=bar_ms,
                cutoff_idx=min(200, n_check // 2),
            )

            cell = evaluate_series_five_configurations(
                symbol=sym,
                timeframe=tf_name,
                bar_ms=bar_ms,
                open_ts=agg["open_ts"],
                close_ts=agg["close_ts"],
                open_=agg["open"],
                high=agg["high"],
                low=agg["low"],
                close=agg["close"],
                volume=agg["volume"],
                spread_bps=agg["spread_bps"],
                funding_rate_bps=agg["funding_rate_bps"],
                book_missing=agg["book_missing"],
                book_stale=agg["book_stale"],
                observation_age_ms=agg["observation_age_ms"],
                effective_obs_lag_ms=agg["effective_obs_lag_ms"],
                bar_invalid_event_count=agg["bar_invalid_event_count"],
                bar_future_rejected_count=agg["bar_future_rejected_count"],
                horizon_bars=1,
                fee_rt_bps=DEFAULT_TAKER_FEE_RT_BPS,
                n_folds=n_folds,
                seed=seed,
            )

            arrs = cell.pop("_oos_arrays", None)
            per_cell[f"{sym}_{tf_name}"] = cell
            if arrs is None:
                continue

            m_len = len(arrs["wins"])
            global_buckets["wins"].append(arrs["wins"])
            global_buckets["losses"].append(arrs["losses"])
            global_buckets["ties"].append(arrs["ties"])
            global_buckets["unresolved"].append(arrs["unresolved"])
            global_buckets["gross_ev_bps"].append(arrs["gross_ev_bps"])
            global_buckets["net_ev_bps"].append(arrs["net_ev_bps"])
            global_buckets["fold_ids"].append(arrs["fold_ids"])
            global_buckets["regimes"].append(arrs["regimes"])
            global_buckets["assets"].append(np.full(m_len, sym, dtype=object))
            global_buckets["timeframes"].append(np.full(m_len, tf_name, dtype=object))
            for cname in config_names:
                global_masks[cname].append(arrs["masks"][cname])

            for grp in ("quality", "uncertainty", "structural"):
                for code, cnt in cell["abstention_reasons"][grp].items():
                    abstention_totals[grp][code] = abstention_totals[grp].get(code, 0) + int(cnt)

    g_wins = np.concatenate(global_buckets["wins"])
    g_losses = np.concatenate(global_buckets["losses"])
    g_ties = np.concatenate(global_buckets["ties"])
    g_unres = np.concatenate(global_buckets["unresolved"])
    g_gross = np.concatenate(global_buckets["gross_ev_bps"])
    g_net = np.concatenate(global_buckets["net_ev_bps"])
    g_folds = np.concatenate(global_buckets["fold_ids"])
    g_regimes = np.concatenate(global_buckets["regimes"])
    g_assets = np.concatenate(global_buckets["assets"])
    g_tfs = np.concatenate(global_buckets["timeframes"])
    g_masks = {c: np.concatenate(global_masks[c]) for c in config_names}

    all_zero_leakage = all(v["zero_leakage_verified"] for v in causality_checks.values())

    def _hit_vec(mask: np.ndarray) -> np.ndarray:
        v = np.full(len(g_wins), np.nan, dtype=np.float64)
        v[mask & g_wins] = 1.0
        v[mask & g_losses] = 0.0
        return v

    base_hv = _hit_vec(g_masks["C0_BASELINE"])
    cand_names = ("C1_QUALITY", "C2_UNCERTAINTY", "C3_STRUCTURAL", "C4_COMBINED")

    global_configs: dict[str, Any] = {}
    cand_pvals: list[float] = []
    cand_paired: dict[str, dict[str, float]] = {}

    for cname in config_names:
        mask = g_masks[cname]
        summary = _summarize_config_metrics(
            emitted_mask=mask,
            wins_mask=g_wins,
            losses_mask=g_losses,
            ties_mask=g_ties,
            unresolved_mask=g_unres,
            gross_ev_bps=g_gross,
            net_ev_bps=g_net,
            seed=seed,
        )
        if cname == "C0_BASELINE":
            summary["paired_vs_baseline"] = {"delta": 0.0, "lcb": 0.0, "ucb": 0.0, "p_value": 1.0}
        else:
            p_res = _paired_block_bootstrap_delta(base_hv, _hit_vec(mask), block_len=25, n_boot=800, seed=seed)
            cand_paired[cname] = p_res
            cand_pvals.append(p_res["p_value"])
            summary["paired_vs_baseline"] = {
                "delta": round(p_res["delta"], 6) if math.isfinite(p_res["delta"]) else None,
                "lcb": round(p_res["lcb"], 6) if math.isfinite(p_res["lcb"]) else None,
                "ucb": round(p_res["ucb"], 6) if math.isfinite(p_res["ucb"]) else None,
                "p_value": round(p_res["p_value"], 6),
            }

        def _group_breakdown(group_arr: np.ndarray, values: Sequence[Any]) -> dict[str, Any]:
            out_g: dict[str, Any] = {}
            for val in values:
                sel = group_arr == val
                cm = mask & sel
                bm = g_masks["C0_BASELINE"] & sel
                cw, cl = int(np.sum(cm & g_wins)), int(np.sum(cm & g_losses))
                bw, bl = int(np.sum(bm & g_wins)), int(np.sum(bm & g_losses))
                chr_ = cw / (cw + cl) if (cw + cl) > 0 else None
                bhr_ = bw / (bw + bl) if (bw + bl) > 0 else None
                out_g[str(val)] = {
                    "opportunities": int(np.sum(sel)),
                    "signals": int(np.sum(cm)),
                    "coverage": round(int(np.sum(cm)) / max(int(np.sum(sel)), 1), 6),
                    "wins": cw,
                    "losses": cl,
                    "hit_rate": round(chr_, 6) if chr_ is not None else None,
                    "delta_vs_baseline": round(chr_ - bhr_, 6) if (chr_ is not None and bhr_ is not None) else None,
                }
            return out_g

        summary["by_asset"] = _group_breakdown(g_assets, symbols)
        summary["by_timeframe"] = _group_breakdown(g_tfs, list(tf_map.keys()))
        summary["by_regime"] = _group_breakdown(g_regimes, ("TREND", "RANGE", "HIGH_VOL", "TRANSITION"))
        summary["by_fold"] = _group_breakdown(g_folds, sorted(set(int(x) for x in g_folds)))
        summary["economic_assessment"] = classify_economic_viability(
            ev_lcb_95_observed_bps=summary["ev_ci_95_observed_bps"]["lcb"]
            if summary["ev_ci_95_observed_bps"]["lcb"] is not None
            else math.nan,
            net_ev_observed_bps=summary["net_ev_observed_bps"]
            if summary["net_ev_observed_bps"] is not None
            else math.nan,
            signals_emitted=summary["signals_emitted"],
        )
        global_configs[cname] = summary

    bh_rej, bonf_rej = apply_bh_fdr_and_bonferroni(cand_pvals, alpha=0.05)
    m_hyp = len(cand_pvals)
    order_p = np.argsort(cand_pvals)
    bh_adj = np.ones(m_hyp, dtype=np.float64)
    running_min = 1.0
    for rank_rev in range(m_hyp - 1, -1, -1):
        idx_h = int(order_p[rank_rev])
        rank = rank_rev + 1
        val = min(running_min, cand_pvals[idx_h] * m_hyp / rank)
        running_min = val
        bh_adj[idx_h] = min(1.0, val)

    classifications: dict[str, Any] = {}
    for i_c, cname in enumerate(cand_names):
        cfg_sum = global_configs[cname]
        cfg_sum["paired_vs_baseline"]["bh_fdr_rejected"] = bool(bh_rej[i_c])
        cfg_sum["paired_vs_baseline"]["bonferroni_rejected"] = bool(bonf_rej[i_c])
        cfg_sum["paired_vs_baseline"]["bh_fdr_adjusted_p"] = round(float(bh_adj[i_c]), 6)

        fold_deltas = [
            v["delta_vs_baseline"]
            for v in cfg_sum["by_fold"].values()
            if v["delta_vs_baseline"] is not None and v["signals"] >= 20
        ]
        asset_deltas = {
            k: v["delta_vs_baseline"]
            for k, v in cfg_sum["by_asset"].items()
            if v["delta_vs_baseline"] is not None and v["signals"] >= 20
        }
        regime_deltas = {
            k: v["delta_vs_baseline"]
            for k, v in cfg_sum["by_regime"].items()
            if v["delta_vs_baseline"] is not None and v["signals"] >= 20
        }

        pr = cand_paired[cname]
        cls_res = classify_selective_improvement(
            signals_emitted=cfg_sum["signals_emitted"],
            coverage=cfg_sum["coverage"],
            delta_hit_rate=pr["delta"] if math.isfinite(pr["delta"]) else 0.0,
            delta_ci_lcb=pr["lcb"] if math.isfinite(pr["lcb"]) else -1.0,
            delta_ci_ucb=pr["ucb"] if math.isfinite(pr["ucb"]) else 1.0,
            bh_fdr_rejected=bool(bh_rej[i_c]),
            fold_deltas=fold_deltas,
            asset_deltas=asset_deltas,
            regime_deltas=regime_deltas,
            zero_leakage_verified=all_zero_leakage,
        )
        cfg_sum["selective_accuracy_verdict"] = cls_res
        classifications[cname] = cls_res

    result = {
        "front": "FRENTE_AE_SELECTIVE_ACCURACY_VALIDATION",
        "domain": "CRYPTO_FUTURES",
        "data_source": "Binance Vision UM Futures 90d real offline (2024-01-01..2024-03-30, outside frozen holdout)",
        "lock_state": get_front_ae_lock_state(),
        "reused_engines_inventory": inventory_reused_engines(),
        "causality_audit": {
            "all_zero_leakage_verified": all_zero_leakage,
            "per_cell": causality_checks,
        },
        "global_comparison": global_configs,
        "classifications": classifications,
        "abstention_reasons_totals": abstention_totals,
        "per_asset_timeframe_cells": per_cell,
        "unobserved_costs_taxonomy": dict(UNOBSERVED_COSTS_TAXONOMY),
        "final_decision": DECISION,
        "elapsed_sec": round(time.monotonic() - t0, 3),
    }

    canonical = {k: v for k, v in result.items() if k != "elapsed_sec"}
    result["reproducibility_sha256"] = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return result
