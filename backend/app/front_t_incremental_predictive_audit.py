"""Frente T — Auditoria de Valor Incremental, Diagnóstico WIN/LOSS e Descoberta de Informação Preditiva.

Módulo estritamente de pesquisa, auditoria e verificação causal para o TITAN VISION AI.
Não cria indicadores redundantes, não habilita influência preditiva da camada visual,
não altera decisões operacionais e preserva integralmente todas as travas de segurança.

DECISION = AGUARDAR.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from app.front_r_visual_predictive_layer import (
    _ema_causal,
    _sma_causal,
)

# ---------------------------------------------------------------------------
# Travas inegociáveis da Frente T
# ---------------------------------------------------------------------------
FRONT_T_LOCK_STATE: dict[str, Any] = {
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_COLLECTION_ENABLED": False,
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "predictive_influence_authorized": False,
    "can_override_operational_contract": False,
    "can_change_decision_from_aguardar": False,
    "DECISION": "AGUARDAR",
}

DEV_CUTOFF_MS = 1797021420000
BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS = 8.0
SUPPORTED_DOMAINS = (
    "CRYPTO_FUTURES",
    "CRYPTO_SPOT",
    "FX_SPOT",
    "CONVENTIONAL_OTHER",
    "XGLOBAL_OTC",
)
SUPPORTED_TIMEFRAMES = ("M1", "M5", "M15")

# ---------------------------------------------------------------------------
# Catálogo matemático, timestamp de disponibilidade e justificativa causal
# ---------------------------------------------------------------------------
FEATURE_SPEC_CATALOG: list[dict[str, str]] = [
    # Baseline (Frentes B–M)
    {
        "name": "ret_1_bps",
        "group": "BASELINE",
        "math_definition": "((c[t] - c[t-1]) / c[t-1]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "Usa apenas fechamentos fechados t-1 e t.",
    },
    {
        "name": "ret_3_bps",
        "group": "BASELINE",
        "math_definition": "((c[t] - c[t-3]) / c[t-3]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "Usa apenas fechamentos fechados t-3 e t.",
    },
    {
        "name": "ret_10_bps",
        "group": "BASELINE",
        "math_definition": "((c[t] - c[t-10]) / c[t-10]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "Usa apenas fechamentos fechados t-10 e t.",
    },
    {
        "name": "rv_20_bps",
        "group": "BASELINE",
        "math_definition": "std(ret_1_bps[t-19..t])",
        "available_at": "close_ts[t]",
        "causal_justification": "Desvio-padrão amostral sobre janela causal passada de 20 barras fechadas.",
    },
    {
        "name": "hl_range_bps",
        "group": "BASELINE",
        "math_definition": "((h[t] - l[t]) / c[t]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "Amplitude do candle fechado t.",
    },
    {
        "name": "body_ratio",
        "group": "BASELINE",
        "math_definition": "(c[t] - o[t]) / max(h[t] - l[t], 1e-12)",
        "available_at": "close_ts[t]",
        "causal_justification": "Razão corpo/amplitude do candle fechado t.",
    },
    {
        "name": "vol_z20",
        "group": "BASELINE",
        "math_definition": "(v[t] - mean(v[t-19..t])) / max(std(v[t-19..t]), 1e-12)",
        "available_at": "close_ts[t]",
        "causal_justification": "Z-score causal de volume nos últimos 20 candles fechados.",
    },
    # R1 — Médias Móveis
    {
        "name": "r1_dist_ema9_bps",
        "group": "R1",
        "math_definition": "((c[t] - EMA9[t]) / EMA9[t]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "EMA 9 recursiva sobre c[0..t].",
    },
    {
        "name": "r1_dist_ema21_bps",
        "group": "R1",
        "math_definition": "((c[t] - EMA21[t]) / EMA21[t]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "EMA 21 recursiva sobre c[0..t].",
    },
    {
        "name": "r1_dist_sma50_bps",
        "group": "R1",
        "math_definition": "((c[t] - SMA50[t]) / SMA50[t]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "SMA 50 sobre c[t-49..t].",
    },
    {
        "name": "r1_slope_ema9_bps",
        "group": "R1",
        "math_definition": "((EMA9[t] - EMA9[t-1]) / EMA9[t-1]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "Inclinação 1-barra da EMA 9 fechada.",
    },
    {
        "name": "r1_cross_9_21_closed",
        "group": "R1",
        "math_definition": "+1 se EMA9[t-1]<=EMA21[t-1] e EMA9[t]>EMA21[t]; -1 no inverso; 0 caso contrário",
        "available_at": "close_ts[t]",
        "causal_justification": "Cruzamento confirmado exclusivamente no fechamento de t.",
    },
    {
        "name": "r1_alignment_code",
        "group": "R1",
        "math_definition": "+1 se c>EMA9>EMA21>SMA50; -1 se c<EMA9<EMA21<SMA50; 0 em conflito",
        "available_at": "close_ts[t]",
        "causal_justification": "Ordenação causal das médias fechadas em t.",
    },
    # R2 — Canal de Tendência
    {
        "name": "r2_channel_slope_bps",
        "group": "R2",
        "math_definition": "(OLS_slope(c[t-19..t]) / mid[t]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "Regressão OLS sobre janela histórica fechada t-19..t.",
    },
    {
        "name": "r2_channel_width_bps",
        "group": "R2",
        "math_definition": "((max(h-mid) + max(mid-l)) / mid[t]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "Desvios máximos observados na janela fechada t-19..t.",
    },
    {
        "name": "r2_channel_pos",
        "group": "R2",
        "math_definition": "(c[t] - lower[t]) / max(upper[t] - lower[t], 1e-12)",
        "available_at": "close_ts[t]",
        "causal_justification": "Posição normalizada do fechamento t dentro do canal causal.",
    },
    {
        "name": "r2_causal_breakout",
        "group": "R2",
        "math_definition": "+1 se c[t] > proj_upper[t-1->t]; -1 se c[t] < proj_lower[t-1->t]; 0 caso contrário",
        "available_at": "close_ts[t]",
        "causal_justification": "Compara fechamento t contra projeção feita em t-1 (zero lookahead).",
    },
    # R3 — Topos e Fundos
    {
        "name": "r3_dist_last_sh_bps",
        "group": "R3",
        "math_definition": "((last_confirmed_sh[t] - c[t]) / c[t]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "Usa apenas pivôs confirmados com k=2 candles fechados à direita (p+2 <= t).",
    },
    {
        "name": "r3_dist_last_sl_bps",
        "group": "R3",
        "math_definition": "((c[t] - last_confirmed_sl[t]) / c[t]) * 10000",
        "available_at": "close_ts[t]",
        "causal_justification": "Usa apenas fundos confirmados com k=2 candles fechados à direita (p+2 <= t).",
    },
    {
        "name": "r3_structure_code",
        "group": "R3",
        "math_definition": "+1 se HH e HL; -1 se LH e LL; 0 se lateral/mista",
        "available_at": "close_ts[t]",
        "causal_justification": "Sequência dos dois últimos topos e fundos já confirmados até t.",
    },
    {
        "name": "r3_bos_signal",
        "group": "R3",
        "math_definition": "+1 se c[t]>last_sh e c[t-1]<=last_sh; -1 se c[t]<last_sl e c[t-1]>=last_sl; 0 caso contrário",
        "available_at": "close_ts[t]",
        "causal_justification": "Rompimento estrutural fechado contra pivô confirmado previamente.",
    },
    # R4 — Scanner Gráfico Interno
    {
        "name": "r4_trend_score",
        "group": "R4",
        "math_definition": "sign(r1_alignment_code + sign(r2_channel_slope_bps) + r3_structure_code)",
        "available_at": "close_ts[t]",
        "causal_justification": "Agregação causal direta dos estados R1, R2 e R3 em t.",
    },
    {
        "name": "r4_regime_vol_code",
        "group": "R4",
        "math_definition": "+1 se rv_20 > p75(rv_20[t-59..t]); -1 se < p25; 0 caso contrário",
        "available_at": "close_ts[t]",
        "causal_justification": "Classificação de volatilidade por quantil causal de 60 barras.",
    },
    {
        "name": "r4_sr_proximity_bps",
        "group": "R4",
        "math_definition": "min(|r3_dist_last_sh_bps|, |r3_dist_last_sl_bps|)",
        "available_at": "close_ts[t]",
        "causal_justification": "Proximidade ao suporte/resistência causal mais próximo.",
    },
    {
        "name": "r4_wait_flag_count",
        "group": "R4",
        "math_definition": "contagem causal de alertas: conflito R1, vol alta, S/R < 5 bps, lateralidade R2/R3",
        "available_at": "close_ts[t]",
        "causal_justification": "Contagem de condições de espera conhecidas no fechamento de t.",
    },
    # R5 — Explicação Visual
    {
        "name": "r5_concordance_count",
        "group": "R5",
        "math_definition": "max(count(dir==+1), count(dir==-1)) entre (R1, R2, R3)",
        "available_at": "close_ts[t]",
        "causal_justification": "Conta componentes visuais fechados concordantes em t.",
    },
    {
        "name": "r5_divergence_count",
        "group": "R5",
        "math_definition": "1 se existem componentes ativos com sinais opostos entre (R1, R2, R3), senão 0",
        "available_at": "close_ts[t]",
        "causal_justification": "Detecta divergência direcional causal entre R1, R2 e R3.",
    },
    {
        "name": "r5_net_consensus",
        "group": "R5",
        "math_definition": "(r1_alignment_code + sign(r2_channel_slope_bps) + r3_structure_code) / 3.0",
        "available_at": "close_ts[t]",
        "causal_justification": "Consenso líquido normalizado dos três blocos visuais em t.",
    },
    # Qualidade dos dados
    {
        "name": "dq_gap_flag",
        "group": "DATA_QUALITY",
        "math_definition": "1 se (t[i] - t[i-1]) > expected_step_ms, senão 0",
        "available_at": "close_ts[t]",
        "causal_justification": "Detecta lacuna temporal observada na chegada da barra t.",
    },
    {
        "name": "dq_zero_range_flag",
        "group": "DATA_QUALITY",
        "math_definition": "1 se h[t]==l[t] ou v[t]<=0, senão 0",
        "available_at": "close_ts[t]",
        "causal_justification": "Detecta barra degenerada no fechamento de t.",
    },
    {
        "name": "dq_spread_z20",
        "group": "DATA_QUALITY",
        "math_definition": "(spread_bps[t] - mean(spread_bps[t-19..t])) / max(std, 1e-12)",
        "available_at": "close_ts[t]",
        "causal_justification": "Z-score causal do spread L1 real observado até t.",
    },
    # Regime de mercado
    {
        "name": "reg_vol_ratio_10_60",
        "group": "MARKET_REGIME",
        "math_definition": "rv_10[t] / max(rv_60[t], 1e-6)",
        "available_at": "close_ts[t]",
        "causal_justification": "Razão entre volatilidade curta (10) e longa (60) fechadas.",
    },
    {
        "name": "reg_trend_efficiency_20",
        "group": "MARKET_REGIME",
        "math_definition": "|c[t] - c[t-20]| / max(sum(|c[k] - c[k-1]|, k=t-19..t), 1e-12)",
        "available_at": "close_ts[t]",
        "causal_justification": "Kaufman Efficiency Ratio causal em janela de 20 barras.",
    },
    {
        "name": "reg_range_compression",
        "group": "MARKET_REGIME",
        "math_definition": "hl_range_bps[t] / max(mean(hl_range_bps[t-19..t]), 1e-6)",
        "available_at": "close_ts[t]",
        "causal_justification": "Razão entre amplitude atual e média móvel causal de 20 barras.",
    },
    # Contexto temporal
    {
        "name": "temp_hour_sin",
        "group": "TEMPORAL",
        "math_definition": "sin(2 * pi * hour_utc(close_ts[t]) / 24)",
        "available_at": "close_ts[t]",
        "causal_justification": "Codificação cíclica determinística do relógio UTC em t.",
    },
    {
        "name": "temp_hour_cos",
        "group": "TEMPORAL",
        "math_definition": "cos(2 * pi * hour_utc(close_ts[t]) / 24)",
        "available_at": "close_ts[t]",
        "causal_justification": "Codificação cíclica determinística do relógio UTC em t.",
    },
    {
        "name": "temp_dow_sin",
        "group": "TEMPORAL",
        "math_definition": "sin(2 * pi * weekday_utc(close_ts[t]) / 7)",
        "available_at": "close_ts[t]",
        "causal_justification": "Dia da semana UTC determinístico em t.",
    },
]

# Os 10 conjuntos incrementais obrigatórios da Seção 3
INCREMENTAL_FEATURE_SETS: dict[str, list[str]] = {
    "S01_BASELINE": [],
    "S02_BASELINE_PLUS_R1": [
        "r1_dist_ema9_bps",
        "r1_dist_ema21_bps",
        "r1_dist_sma50_bps",
        "r1_slope_ema9_bps",
        "r1_cross_9_21_closed",
        "r1_alignment_code",
    ],
    "S03_BASELINE_PLUS_R2": [
        "r2_channel_slope_bps",
        "r2_channel_width_bps",
        "r2_channel_pos",
        "r2_causal_breakout",
    ],
    "S04_BASELINE_PLUS_R3": [
        "r3_dist_last_sh_bps",
        "r3_dist_last_sl_bps",
        "r3_structure_code",
        "r3_bos_signal",
    ],
    "S05_BASELINE_PLUS_R4": [
        "r4_trend_score",
        "r4_regime_vol_code",
        "r4_sr_proximity_bps",
        "r4_wait_flag_count",
    ],
    "S06_BASELINE_PLUS_R5": [
        "r5_concordance_count",
        "r5_divergence_count",
        "r5_net_consensus",
    ],
    "S07_BASELINE_PLUS_R1_R2_R3_JUSTIFIED": [
        "r1_alignment_code",
        "r2_channel_pos",
        "r2_causal_breakout",
        "r3_structure_code",
        "r3_bos_signal",
    ],
    "S08_BASELINE_PLUS_DATA_QUALITY": [
        "dq_gap_flag",
        "dq_zero_range_flag",
        "dq_spread_z20",
    ],
    "S09_BASELINE_PLUS_MARKET_REGIME": [
        "reg_vol_ratio_10_60",
        "reg_trend_efficiency_20",
        "reg_range_compression",
    ],
    "S10_BASELINE_PLUS_TEMPORAL": [
        "temp_hour_sin",
        "temp_hour_cos",
        "temp_dow_sin",
    ],
}

# Os 12 componentes individuais R1–R5 obrigatórios da Seção 6
INDIVIDUAL_VISUAL_COMPONENTS: dict[str, list[str]] = {
    "C01_EMA_9": ["r1_dist_ema9_bps"],
    "C02_EMA_21": ["r1_dist_ema21_bps"],
    "C03_SMA_50": ["r1_dist_sma50_bps"],
    "C04_INCLINACAO": ["r1_slope_ema9_bps"],
    "C05_CRUZAMENTOS": ["r1_cross_9_21_closed"],
    "C06_CANAL_TENDENCIA": ["r2_channel_slope_bps", "r2_channel_width_bps", "r2_causal_breakout"],
    "C07_POSICAO_CANAL": ["r2_channel_pos"],
    "C08_SWING_HIGHS_LOWS": ["r3_dist_last_sh_bps", "r3_dist_last_sl_bps"],
    "C09_ESTRUTURA_HH_HL_LH_LL": ["r3_structure_code"],
    "C10_BOS_UP_DOWN": ["r3_bos_signal"],
    "C11_SCANNER_R4": ["r4_trend_score", "r4_regime_vol_code", "r4_sr_proximity_bps", "r4_wait_flag_count"],
    "C12_EXPLICACAO_R5": ["r5_concordance_count", "r5_divergence_count", "r5_net_consensus"],
}

BASELINE_FEATURE_NAMES = [
    "ret_1_bps",
    "ret_3_bps",
    "ret_10_bps",
    "rv_20_bps",
    "hl_range_bps",
    "body_ratio",
    "vol_z20",
]


# ---------------------------------------------------------------------------
# Agregação causal de OHLCV + book L1 para M1 / M5 / M15
# ---------------------------------------------------------------------------
def aggregate_ohlcv_causal(
    data: dict[str, np.ndarray],
    tf_bars: int,
) -> dict[str, np.ndarray]:
    """Agrega barras M1 fechadas em M1/M5/M15 sem lookahead (apenas blocos completos)."""
    if tf_bars <= 1:
        return {k: np.asarray(v, dtype=np.float64).copy() for k, v in data.items()}

    n = len(data["c"])
    n_blocks = n // tf_bars
    if n_blocks == 0:
        return {k: np.asarray([], dtype=np.float64) for k in data}

    m = n_blocks * tf_bars
    t = data["t"][:m].reshape(n_blocks, tf_bars)[:, 0]
    close_ts = data["close_ts"][:m].reshape(n_blocks, tf_bars)[:, -1]
    o = data["o"][:m].reshape(n_blocks, tf_bars)[:, 0]
    h = np.max(data["h"][:m].reshape(n_blocks, tf_bars), axis=1)
    l = np.min(data["l"][:m].reshape(n_blocks, tf_bars), axis=1)
    c = data["c"][:m].reshape(n_blocks, tf_bars)[:, -1]
    v = np.sum(data["v"][:m].reshape(n_blocks, tf_bars), axis=1)
    out = {
        "t": t.astype(np.float64),
        "close_ts": close_ts.astype(np.float64),
        "o": o.astype(np.float64),
        "h": h.astype(np.float64),
        "l": l.astype(np.float64),
        "c": c.astype(np.float64),
        "v": v.astype(np.float64),
    }
    if "spread_bps" in data:
        # Spread L1 no fechamento da barra agregada (momento real de entrada)
        out["spread_bps"] = data["spread_bps"][:m].reshape(n_blocks, tf_bars)[:, -1].astype(np.float64)
    return out


# ---------------------------------------------------------------------------
# Extração unificada e 100% causal de todas as features (Baseline + R1–R5 + DQ + Regime + Temporal)
# ---------------------------------------------------------------------------
def extract_all_causal_features(
    t: np.ndarray,
    close_ts: np.ndarray,
    o: np.ndarray,
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
    v: np.ndarray,
    spread_bps: np.ndarray | None = None,
    *,
    expected_step_ms: int = 60_000,
    channel_window: int = 20,
    swing_confirm_bars: int = 2,
) -> dict[str, np.ndarray]:
    """Extrai todas as features da Frente T usando estritamente dados 0..i em cada barra i."""
    t_arr = np.asarray(t, dtype=np.float64)
    cts_arr = np.asarray(close_ts, dtype=np.float64)
    o_arr = np.asarray(o, dtype=np.float64)
    h_arr = np.asarray(h, dtype=np.float64)
    l_arr = np.asarray(l, dtype=np.float64)
    c_arr = np.asarray(c, dtype=np.float64)
    v_arr = np.asarray(v, dtype=np.float64)
    sp_arr = np.asarray(spread_bps, dtype=np.float64) if spread_bps is not None else np.zeros_like(c_arr)

    n = len(c_arr)
    feats: dict[str, np.ndarray] = {
        spec["name"]: np.full(n, np.nan, dtype=np.float64) for spec in FEATURE_SPEC_CATALOG
    }
    if n == 0:
        return feats

    # Baseline OHLCV
    ret1 = np.full(n, np.nan, dtype=np.float64)
    if n > 1:
        ret1[1:] = ((c_arr[1:] - c_arr[:-1]) / np.maximum(c_arr[:-1], 1e-12)) * 10_000.0
    feats["ret_1_bps"] = ret1
    if n > 3:
        feats["ret_3_bps"][3:] = ((c_arr[3:] - c_arr[:-3]) / np.maximum(c_arr[:-3], 1e-12)) * 10_000.0
    if n > 10:
        feats["ret_10_bps"][10:] = ((c_arr[10:] - c_arr[:-10]) / np.maximum(c_arr[:-10], 1e-12)) * 10_000.0

    hl_bps = ((h_arr - l_arr) / np.maximum(c_arr, 1e-12)) * 10_000.0
    feats["hl_range_bps"] = hl_bps
    feats["body_ratio"] = (c_arr - o_arr) / np.maximum(h_arr - l_arr, 1e-12)

    rv10 = np.full(n, np.nan, dtype=np.float64)
    rv20 = np.full(n, np.nan, dtype=np.float64)
    rv60 = np.full(n, np.nan, dtype=np.float64)

    for i in range(n):
        if i >= 10:
            seg10 = ret1[i - 9 : i + 1]
            if np.all(np.isfinite(seg10)):
                rv10[i] = float(np.std(seg10))
        if i >= 20:
            seg20 = ret1[i - 19 : i + 1]
            if np.all(np.isfinite(seg20)):
                rv20[i] = float(np.std(seg20))
        if i >= 60:
            seg60 = ret1[i - 59 : i + 1]
            if np.all(np.isfinite(seg60)):
                rv60[i] = float(np.std(seg60))
        if i >= 19:
            vseg = v_arr[i - 19 : i + 1]
            vstd = float(np.std(vseg))
            feats["vol_z20"][i] = (v_arr[i] - float(np.mean(vseg))) / max(vstd, 1e-12)

            hl_mean = float(np.mean(hl_bps[i - 19 : i + 1]))
            feats["reg_range_compression"][i] = hl_bps[i] / max(hl_mean, 1e-6)

            sseg = sp_arr[i - 19 : i + 1]
            if np.all(np.isfinite(sseg)):
                sstd = float(np.std(sseg))
                feats["dq_spread_z20"][i] = (sp_arr[i] - float(np.mean(sseg))) / max(sstd, 1e-12) if sstd > 1e-12 else 0.0
            else:
                feats["dq_spread_z20"][i] = 0.0

        if i >= 20:
            path = float(np.sum(np.abs(np.diff(c_arr[i - 20 : i + 1]))))
            feats["reg_trend_efficiency_20"][i] = abs(c_arr[i] - c_arr[i - 20]) / max(path, 1e-12)
        if math.isfinite(rv10[i]) and math.isfinite(rv60[i]):
            feats["reg_vol_ratio_10_60"][i] = rv10[i] / max(rv60[i], 1e-6)

        # Data quality flags
        feats["dq_gap_flag"][i] = 1.0 if (i >= 1 and (t_arr[i] - t_arr[i - 1]) > expected_step_ms * 1.05) else 0.0
        feats["dq_zero_range_flag"][i] = 1.0 if (h_arr[i] <= l_arr[i] or v_arr[i] <= 0.0) else 0.0

        # Temporal features (UTC)
        ts_sec = cts_arr[i] / 1000.0
        if math.isfinite(ts_sec) and ts_sec > 0:
            dt = datetime.fromtimestamp(ts_sec, tz=timezone.utc)
            hour_f = dt.hour + dt.minute / 60.0
            feats["temp_hour_sin"][i] = math.sin(2.0 * math.pi * hour_f / 24.0)
            feats["temp_hour_cos"][i] = math.cos(2.0 * math.pi * hour_f / 24.0)
            feats["temp_dow_sin"][i] = math.sin(2.0 * math.pi * dt.weekday() / 7.0)

    feats["rv_20_bps"] = rv20

    # R1–R5 estritamente causais
    ema9 = _ema_causal(c_arr, 9)
    ema21 = _ema_causal(c_arr, 21)
    sma50 = _sma_causal(c_arr, 50)

    w = max(5, int(channel_window))
    x = np.arange(w, dtype=np.float64)
    x_mean = float(np.mean(x))
    x_centered = x - x_mean
    x_denom = float(np.sum(x_centered ** 2))

    k = max(1, int(swing_confirm_bars))
    confirmed_sh: list[float] = []
    confirmed_sl: list[float] = []
    prev_proj_upper = np.nan
    prev_proj_lower = np.nan

    for i in range(n):
        px = c_arr[i]
        if px <= 0:
            continue

        # R1
        if math.isfinite(ema9[i]) and ema9[i] > 0:
            feats["r1_dist_ema9_bps"][i] = ((px - ema9[i]) / ema9[i]) * 10_000.0
        if math.isfinite(ema21[i]) and ema21[i] > 0:
            feats["r1_dist_ema21_bps"][i] = ((px - ema21[i]) / ema21[i]) * 10_000.0
        if math.isfinite(sma50[i]) and sma50[i] > 0:
            feats["r1_dist_sma50_bps"][i] = ((px - sma50[i]) / sma50[i]) * 10_000.0
        if i >= 1 and math.isfinite(ema9[i]) and math.isfinite(ema9[i - 1]) and ema9[i - 1] > 0:
            feats["r1_slope_ema9_bps"][i] = ((ema9[i] - ema9[i - 1]) / ema9[i - 1]) * 10_000.0
        if i >= 1 and math.isfinite(ema9[i]) and math.isfinite(ema21[i]) and math.isfinite(ema9[i - 1]) and math.isfinite(ema21[i - 1]):
            if ema9[i - 1] <= ema21[i - 1] and ema9[i] > ema21[i]:
                feats["r1_cross_9_21_closed"][i] = 1.0
            elif ema9[i - 1] >= ema21[i - 1] and ema9[i] < ema21[i]:
                feats["r1_cross_9_21_closed"][i] = -1.0
            else:
                feats["r1_cross_9_21_closed"][i] = 0.0
        else:
            feats["r1_cross_9_21_closed"][i] = 0.0

        if math.isfinite(ema9[i]) and math.isfinite(ema21[i]):
            if math.isfinite(sma50[i]):
                if px > ema9[i] > ema21[i] > sma50[i]:
                    feats["r1_alignment_code"][i] = 1.0
                elif px < ema9[i] < ema21[i] < sma50[i]:
                    feats["r1_alignment_code"][i] = -1.0
                else:
                    feats["r1_alignment_code"][i] = 0.0
            else:
                feats["r1_alignment_code"][i] = 1.0 if px > ema9[i] > ema21[i] else (-1.0 if px < ema9[i] < ema21[i] else 0.0)

        # R2
        if i >= w - 1:
            seg_c = c_arr[i - w + 1 : i + 1]
            seg_h = h_arr[i - w + 1 : i + 1]
            seg_l = l_arr[i - w + 1 : i + 1]
            y_mean = float(np.mean(seg_c))
            slope = float(np.dot(x_centered, seg_c - y_mean) / x_denom)
            intercept = y_mean - slope * x_mean
            mid_line = intercept + slope * x
            up_dev = max(float(np.max(seg_h - mid_line)), 1e-12)
            lo_dev = max(float(np.max(mid_line - seg_l)), 1e-12)
            last_mid = float(mid_line[-1])
            width = max(up_dev + lo_dev, 1e-12)
            feats["r2_channel_slope_bps"][i] = (slope / last_mid) * 10_000.0 if last_mid > 0 else 0.0
            feats["r2_channel_width_bps"][i] = (width / last_mid) * 10_000.0 if last_mid > 0 else 0.0
            feats["r2_channel_pos"][i] = (px - (last_mid - lo_dev)) / width

            if math.isfinite(prev_proj_upper) and math.isfinite(prev_proj_lower):
                if px > prev_proj_upper:
                    feats["r2_causal_breakout"][i] = 1.0
                elif px < prev_proj_lower:
                    feats["r2_causal_breakout"][i] = -1.0
                else:
                    feats["r2_causal_breakout"][i] = 0.0
            else:
                feats["r2_causal_breakout"][i] = 0.0

            next_mid = intercept + slope * w
            prev_proj_upper = next_mid + up_dev
            prev_proj_lower = next_mid - lo_dev

        # R3 (confirmação estritamente causal com k barras fechadas à direita)
        p = i - k
        if p >= k:
            win_h = h_arr[p - k : p + k + 1]
            win_l = l_arr[p - k : p + k + 1]
            if h_arr[p] >= float(np.max(win_h)) and h_arr[p] > float(np.min(win_h)):
                confirmed_sh.append(float(h_arr[p]))
            if l_arr[p] <= float(np.min(win_l)) and l_arr[p] < float(np.max(win_l)):
                confirmed_sl.append(float(l_arr[p]))

        if confirmed_sh:
            feats["r3_dist_last_sh_bps"][i] = ((confirmed_sh[-1] - px) / px) * 10_000.0
        if confirmed_sl:
            feats["r3_dist_last_sl_bps"][i] = ((px - confirmed_sl[-1]) / px) * 10_000.0
        if len(confirmed_sh) >= 2 and len(confirmed_sl) >= 2:
            if confirmed_sh[-1] > confirmed_sh[-2] and confirmed_sl[-1] > confirmed_sl[-2]:
                feats["r3_structure_code"][i] = 1.0
            elif confirmed_sh[-1] < confirmed_sh[-2] and confirmed_sl[-1] < confirmed_sl[-2]:
                feats["r3_structure_code"][i] = -1.0
            else:
                feats["r3_structure_code"][i] = 0.0
        else:
            feats["r3_structure_code"][i] = 0.0

        bos = 0.0
        if i >= 1:
            if confirmed_sh and px > confirmed_sh[-1] and c_arr[i - 1] <= confirmed_sh[-1]:
                bos = 1.0
            elif confirmed_sl and px < confirmed_sl[-1] and c_arr[i - 1] >= confirmed_sl[-1]:
                bos = -1.0
        feats["r3_bos_signal"][i] = bos

        # R4 e R5 (derivados causalmente de R1, R2, R3 e rv20 em i)
        r1_dir = feats["r1_alignment_code"][i] if math.isfinite(feats["r1_alignment_code"][i]) else 0.0
        r2_slp = feats["r2_channel_slope_bps"][i] if math.isfinite(feats["r2_channel_slope_bps"][i]) else 0.0
        r2_dir = 1.0 if r2_slp > 0.35 else (-1.0 if r2_slp < -0.35 else 0.0)
        r3_dir = feats["r3_structure_code"][i] if math.isfinite(feats["r3_structure_code"][i]) else 0.0

        s_sum = r1_dir + r2_dir + r3_dir
        feats["r4_trend_score"][i] = 1.0 if s_sum > 0 else (-1.0 if s_sum < 0 else 0.0)

        vol_code = 0.0
        if i >= 60 and math.isfinite(rv20[i]):
            vwin = rv20[i - 59 : i + 1]
            vfin = vwin[np.isfinite(vwin)]
            if len(vfin) >= 20:
                p75 = float(np.percentile(vfin, 75))
                p25 = float(np.percentile(vfin, 25))
                if rv20[i] > p75:
                    vol_code = 1.0
                elif rv20[i] < p25:
                    vol_code = -1.0
        feats["r4_regime_vol_code"][i] = vol_code

        d_sh = abs(feats["r3_dist_last_sh_bps"][i]) if math.isfinite(feats["r3_dist_last_sh_bps"][i]) else np.nan
        d_sl = abs(feats["r3_dist_last_sl_bps"][i]) if math.isfinite(feats["r3_dist_last_sl_bps"][i]) else np.nan
        if math.isfinite(d_sh) and math.isfinite(d_sl):
            sr_prox = min(d_sh, d_sl)
        elif math.isfinite(d_sh):
            sr_prox = d_sh
        elif math.isfinite(d_sl):
            sr_prox = d_sl
        else:
            sr_prox = np.nan
        feats["r4_sr_proximity_bps"][i] = sr_prox

        wait_flags = 0.0
        if r1_dir == 0.0:
            wait_flags += 1.0
        if vol_code > 0.0:
            wait_flags += 1.0
        if math.isfinite(sr_prox) and sr_prox < 5.0:
            wait_flags += 1.0
        if r2_dir == 0.0 and r3_dir == 0.0:
            wait_flags += 1.0
        feats["r4_wait_flag_count"][i] = wait_flags

        pos_cnt = float(sum(1 for d in (r1_dir, r2_dir, r3_dir) if d > 0))
        neg_cnt = float(sum(1 for d in (r1_dir, r2_dir, r3_dir) if d < 0))
        feats["r5_concordance_count"][i] = max(pos_cnt, neg_cnt)
        feats["r5_divergence_count"][i] = 1.0 if (pos_cnt > 0 and neg_cnt > 0) else 0.0
        feats["r5_net_consensus"][i] = s_sum / 3.0

    return feats


def assemble_matrix(feats: dict[str, np.ndarray], names: list[str]) -> np.ndarray:
    return np.column_stack([feats[name] for name in names])


# ---------------------------------------------------------------------------
# Teste adversarial de perturbação futura (Zero Leakage)
# ---------------------------------------------------------------------------
def verify_zero_future_leakage(
    data: dict[str, np.ndarray],
    *,
    expected_step_ms: int = 60_000,
) -> dict[str, Any]:
    """Altera drasticamente barras futuras (> split) e exige max_abs_diff == 0.0 em 0..split."""
    n = len(data["c"])
    split = n // 2
    orig = extract_all_causal_features(
        data["t"], data["close_ts"], data["o"], data["h"], data["l"], data["c"], data["v"],
        data.get("spread_bps"), expected_step_ms=expected_step_ms,
    )
    pert_data = {k: np.asarray(v, dtype=np.float64).copy() for k, v in data.items()}
    pert_data["o"][split + 1 :] *= 3.4
    pert_data["h"][split + 1 :] *= 3.7
    pert_data["l"][split + 1 :] *= 3.1
    pert_data["c"][split + 1 :] *= 3.5
    pert_data["v"][split + 1 :] *= 5.0
    if "spread_bps" in pert_data:
        pert_data["spread_bps"][split + 1 :] *= 4.0

    pert = extract_all_causal_features(
        pert_data["t"], pert_data["close_ts"], pert_data["o"], pert_data["h"],
        pert_data["l"], pert_data["c"], pert_data["v"],
        pert_data.get("spread_bps"), expected_step_ms=expected_step_ms,
    )

    max_diff_overall = 0.0
    per_feature_max: dict[str, float] = {}
    for name in orig:
        a = orig[name][: split + 1]
        b = pert[name][: split + 1]
        both_nan = np.isnan(a) & np.isnan(b)
        diff = np.where(both_nan, 0.0, np.abs(np.nan_to_num(a - b, nan=999.0)))
        mx = float(np.max(diff)) if len(diff) else 0.0
        per_feature_max[name] = mx
        if mx > max_diff_overall:
            max_diff_overall = mx

    return {
        "n_bars": int(n),
        "split_index": int(split),
        "n_features_checked": len(orig),
        "max_abs_diff": max_diff_overall,
        "zero_leakage": max_diff_overall == 0.0,
    }


# ---------------------------------------------------------------------------
# Análise de correlação e redundância contra Baseline
# ---------------------------------------------------------------------------
def compute_redundancy_against_baseline(
    feats: dict[str, np.ndarray],
    extra_names: list[str],
    valid_mask: np.ndarray,
) -> dict[str, Any]:
    """Calcula correlação máxima, R² médio/máximo explicado pelo Baseline e VIF."""
    if not extra_names:
        return {
            "n_extra_features": 0,
            "max_abs_corr_with_baseline": 0.0,
            "mean_r2_explained_by_baseline": 0.0,
            "max_r2_explained_by_baseline": 0.0,
            "max_vif": 1.0,
            "redundancy_classification": "BASELINE_REFERENCE",
        }

    Xb = assemble_matrix(feats, BASELINE_FEATURE_NAMES)[valid_mask]
    Xe = assemble_matrix(feats, extra_names)[valid_mask]
    if len(Xb) < 30:
        return {
            "n_extra_features": len(extra_names),
            "max_abs_corr_with_baseline": 0.0,
            "mean_r2_explained_by_baseline": 0.0,
            "max_r2_explained_by_baseline": 0.0,
            "max_vif": 1.0,
            "redundancy_classification": "INSUFFICIENT_SAMPLE",
        }

    # Padronização para regressão OLS estável
    xb_mu = np.mean(Xb, axis=0)
    xb_sd = np.where(np.std(Xb, axis=0) > 1e-12, np.std(Xb, axis=0), 1.0)
    Zb = (Xb - xb_mu) / xb_sd
    Zb_aug = np.column_stack([np.ones(len(Zb)), Zb])

    max_corr = 0.0
    r2_list: list[float] = []
    for j in range(Xe.shape[1]):
        col = Xe[:, j]
        col_sd = float(np.std(col))
        if col_sd < 1e-12:
            r2_list.append(0.0)
            continue
        zc = (col - float(np.mean(col))) / col_sd
        corrs = np.abs(np.mean(Zb * zc[:, None], axis=0))
        mc = float(np.max(corrs))
        if mc > max_corr:
            max_corr = mc

        # OLS R² de col explicado pelo baseline
        beta, *_ = np.linalg.lstsq(Zb_aug, zc, rcond=None)
        pred = Zb_aug @ beta
        ss_res = float(np.sum((zc - pred) ** 2))
        ss_tot = float(np.sum((zc - float(np.mean(zc))) ** 2))
        r2 = max(0.0, min(0.999, 1.0 - ss_res / max(ss_tot, 1e-12)))
        r2_list.append(r2)

    mean_r2 = float(np.mean(r2_list)) if r2_list else 0.0
    max_r2 = float(np.max(r2_list)) if r2_list else 0.0
    max_vif = min(999.0, 1.0 / max(1.0 - max_r2, 1e-3))

    if mean_r2 >= 0.50 or max_corr >= 0.75:
        cls = "HIGH_REDUNDANCY"
    elif mean_r2 >= 0.20 or max_corr >= 0.45:
        cls = "MODERATE_REDUNDANCY"
    else:
        cls = "LOW_REDUNDANCY"

    return {
        "n_extra_features": len(extra_names),
        "max_abs_corr_with_baseline": round(max_corr, 4),
        "mean_r2_explained_by_baseline": round(mean_r2, 4),
        "max_r2_explained_by_baseline": round(max_r2, 4),
        "max_vif": round(max_vif, 2),
        "redundancy_classification": cls,
    }


# ---------------------------------------------------------------------------
# Purged Walk-Forward OOS + Moving Block Bootstrap + BH/FDR + Bonferroni
# ---------------------------------------------------------------------------
def purged_walk_forward_oos_predictions(
    X: np.ndarray,
    y_ret_bps: np.ndarray,
    *,
    n_folds: int = 5,
    purge: int = 3,
    embargo: int = 5,
    l2_reg: float = 10.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Gera previsões OOS estritamente causais via Purged Walk-Forward com Ridge L2."""
    n = len(y_ret_bps)
    preds = np.full(n, np.nan, dtype=np.float64)
    oos_mask = np.zeros(n, dtype=bool)
    if n < 120:
        return preds, oos_mask

    fold_size = n // (n_folds + 1)
    if fold_size < 15:
        return preds, oos_mask

    d = X.shape[1]
    eye = np.eye(d + 1, dtype=np.float64)
    eye[0, 0] = 0.0  # não regulariza intercepto

    for fold in range(n_folds):
        train_end = (fold + 1) * fold_size - purge
        test_start = (fold + 1) * fold_size + embargo
        test_end = min(n, (fold + 2) * fold_size)
        if train_end < 40 or test_start >= test_end:
            continue

        Xtr = X[:train_end]
        ytr = y_ret_bps[:train_end]
        tr_ok = np.all(np.isfinite(Xtr), axis=1) & np.isfinite(ytr)
        Xtr = Xtr[tr_ok]
        ytr = ytr[tr_ok]
        if len(Xtr) < 30:
            continue

        mu = np.mean(Xtr, axis=0)
        sd = np.where(np.std(Xtr, axis=0) > 1e-12, np.std(Xtr, axis=0), 1.0)
        Ztr = np.clip((Xtr - mu) / sd, -6.0, 6.0)
        Ztr_aug = np.column_stack([np.ones(len(Ztr)), Ztr])

        A = Ztr_aug.T @ Ztr_aug + l2_reg * eye
        b = Ztr_aug.T @ ytr
        w = np.linalg.solve(A, b)

        Xte = X[test_start:test_end]
        te_ok = np.all(np.isfinite(Xte), axis=1)
        if np.any(te_ok):
            Zte = np.clip((Xte[te_ok] - mu) / sd, -6.0, 6.0)
            Zte_aug = np.column_stack([np.ones(len(Zte)), Zte])
            p_vals = Zte_aug @ w
            idxs = np.arange(test_start, test_end)[te_ok]
            preds[idxs] = p_vals
            oos_mask[idxs] = True

    return preds, oos_mask


def moving_block_bootstrap_ci(
    series: np.ndarray,
    *,
    block_len: int = 20,
    n_boot: int = 1000,
    seed: int = 20261226,
) -> dict[str, float]:
    """Moving Block Bootstrap temporal (IC 95% e p-valor unilateral H1: mean > 0)."""
    arr = np.asarray(series, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n < 20:
        return {"mean": 0.0, "lcb_95": -999.0, "ucb_95": 999.0, "p_value": 1.0, "n": int(n)}

    bl = max(2, min(block_len, n // 4))
    n_blocks = int(math.ceil(n / bl))
    max_start = max(1, n - bl + 1)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, max_start, size=(n_boot, n_blocks))
    offsets = np.arange(bl)[None, None, :]
    idx = (starts[:, :, None] + offsets).reshape(n_boot, n_blocks * bl)[:, :n]
    means = np.mean(arr[idx], axis=1)

    obs_mean = float(np.mean(arr))
    lcb = float(np.percentile(means, 2.5))
    ucb = float(np.percentile(means, 97.5))
    p_val = float((np.sum(means <= 0.0) + 1) / (n_boot + 1))
    return {
        "mean": round(obs_mean, 4),
        "lcb_95": round(lcb, 4),
        "ucb_95": round(ucb, 4),
        "p_value": round(p_val, 6),
        "n": int(n),
    }


def apply_bh_fdr_and_bonferroni(
    p_values: list[float],
    *,
    alpha: float = 0.05,
) -> tuple[list[bool], list[bool]]:
    """Aplica correção Benjamini-Hochberg (FDR) e Bonferroni."""
    m = len(p_values)
    if m == 0:
        return [], []
    order = np.argsort(p_values)
    bh_pass = [False] * m
    max_k = -1
    for rank, orig_idx in enumerate(order, start=1):
        if p_values[orig_idx] <= (rank / m) * alpha:
            max_k = rank
    if max_k > 0:
        for rank in range(1, max_k + 1):
            bh_pass[int(order[rank - 1])] = True
    bonf_pass = [bool(p <= alpha / m) for p in p_values]
    return bh_pass, bonf_pass


def evaluate_oos_pnl_series(
    preds: np.ndarray,
    y_ret_bps: np.ndarray,
    cost_bps: np.ndarray,
    oos_mask: np.ndarray,
) -> dict[str, Any]:
    """Calcula série de PnL bruto, PnL líquido e taxa de acerto direcional OOS."""
    ok = oos_mask & np.isfinite(preds) & np.isfinite(y_ret_bps) & np.isfinite(cost_bps)
    if int(np.sum(ok)) < 20:
        return {
            "n_oos": int(np.sum(ok)),
            "gross_wr": 0.0,
            "net_wr": 0.0,
            "gross_ev_bps": 0.0,
            "net_ev_bps": 0.0,
            "net_ev_lcb_95": -999.0,
            "net_ev_ucb_95": 999.0,
            "net_ev_p_value": 1.0,
            "net_series": np.array([], dtype=np.float64),
            "gross_series": np.array([], dtype=np.float64),
            "ok_mask": ok,
        }

    sig = np.where(preds[ok] >= 0.0, 1.0, -1.0)
    gross = sig * y_ret_bps[ok]
    net = gross - cost_bps[ok]
    boot = moving_block_bootstrap_ci(net)
    return {
        "n_oos": int(np.sum(ok)),
        "gross_wr": round(float(np.mean(gross > 0.0)), 4),
        "net_wr": round(float(np.mean(net > 0.0)), 4),
        "gross_ev_bps": round(float(np.mean(gross)), 4),
        "net_ev_bps": boot["mean"],
        "net_ev_lcb_95": boot["lcb_95"],
        "net_ev_ucb_95": boot["ucb_95"],
        "net_ev_p_value": boot["p_value"],
        "net_series": net,
        "gross_series": gross,
        "ok_mask": ok,
    }


# ---------------------------------------------------------------------------
# Seção 4: Diagnóstico WIN/LOSS — Parte A (union_obs.json somente leitura)
# ---------------------------------------------------------------------------
def diagnose_union_observations_readonly(union_obs_path: str | Path) -> dict[str, Any]:
    """Inventário e diagnóstico estrito das observações históricas em union_obs.json.

    Nunca classifica observações não liquidadas (result=None) como LOSS e nunca inventa
    causas para contextos ausentes (ex.: OHLCV não anexado).
    """
    p = Path(union_obs_path)
    with p.open("r", encoding="utf-8") as f:
        obs = json.load(f)

    counts = {
        "WIN": 0,
        "LOSS": 0,
        "TIE": 0,
        "UNSETTLED_PENDING": 0,
        "INSUFFICIENT_DATA": 0,
    }
    by_symbol: dict[str, dict[str, int]] = {}
    by_timeframe: dict[str, dict[str, int]] = {}
    by_stage: dict[str, dict[str, int]] = {}
    loss_records: list[dict[str, Any]] = []
    unsettled_records: list[dict[str, Any]] = []

    for row in obs:
        raw_res = row.get("result")
        entry_close = row.get("entry_close")
        exit_close = row.get("exit_close")
        settled_at = row.get("settled_at_ms")

        if raw_res == "WIN":
            cat = "WIN"
        elif raw_res == "LOSS":
            cat = "LOSS"
        elif raw_res in ("EMPATE", "TIE", "DRAW"):
            cat = "TIE"
        elif raw_res is None and settled_at is None:
            cat = "UNSETTLED_PENDING"
        else:
            cat = "INSUFFICIENT_DATA"

        counts[cat] += 1

        sym = str(row.get("symbol") or "UNKNOWN")
        tf = str(row.get("timeframe") or "UNKNOWN")
        stg = str(row.get("stage") or "UNKNOWN")
        for bucket_map, key in ((by_symbol, sym), (by_timeframe, tf), (by_stage, stg)):
            bucket_map.setdefault(key, {"WIN": 0, "LOSS": 0, "TIE": 0, "UNSETTLED_PENDING": 0, "INSUFFICIENT_DATA": 0})
            bucket_map[key][cat] += 1

        decided_ms = row.get("decided_at_ms")
        bucket_ms = row.get("bucket_ms")
        due_ms = row.get("due_at_ms")
        decision_lag_ms = (decided_ms - bucket_ms) if (decided_ms is not None and bucket_ms is not None) else None
        settlement_lag_ms = (settled_at - due_ms) if (settled_at is not None and due_ms is not None) else None

        if cat == "LOSS":
            loss_records.append(
                {
                    "id": row.get("id"),
                    "symbol": sym,
                    "timeframe": tf,
                    "direction": row.get("direction"),
                    "stage": stg,
                    "veto_reason": row.get("veto_reason"),
                    "regime_state": row.get("regime_state"),
                    "meta_label_score": row.get("meta_label_score"),
                    "mtf_score": row.get("mtf_score"),
                    "cert_expectancy": row.get("cert_expectancy"),
                    "entry_close": entry_close,
                    "exit_close": exit_close,
                    "decision_lag_ms": decision_lag_ms,
                    "settlement_lag_ms": settlement_lag_ms,
                    "hypothetical_pnl": row.get("hypothetical_pnl"),
                    "ohlcv_visual_context_status": "INSUFFICIENT_CONTEXT_DATA_NO_OHLCV_ATTACHED",
                    "execution_status": "VETOED_NOT_EXECUTED_REAL",
                }
            )
        elif cat == "UNSETTLED_PENDING":
            unsettled_records.append(
                {
                    "id": row.get("id"),
                    "symbol": sym,
                    "timeframe": tf,
                    "direction": row.get("direction"),
                    "stage": stg,
                    "classified_as_loss": False,
                    "reason": "result=None e settled_at_ms=None (operação não liquidada; jamais classificada como LOSS).",
                }
            )

    decided_min = min((r.get("decided_at_ms") or 0) for r in obs) if obs else 0
    decided_max = max((r.get("decided_at_ms") or 0) for r in obs) if obs else 0

    return {
        "source_file": str(p),
        "read_only": True,
        "total_observations": len(obs),
        "counts": counts,
        "unknown_classified_as_loss": 0,
        "real_executed_count": 0,
        "all_vetoed_by_system": counts["WIN"] + counts["LOSS"] + counts["TIE"] + counts["UNSETTLED_PENDING"] == len(obs),
        "decided_at_ms_min": decided_min,
        "decided_at_ms_max": decided_max,
        "note_on_timestamps": (
            "Observações de log vetado da auditoria GB-70 (XGLOBAL_OTC, 2026-12-20); "
            "utilizadas exclusivamente em modo leitura para inventário descritivo, "
            "nunca para treino, calibração ou seleção de modelo. Holdout congelado permanece intocado."
        ),
        "by_symbol": by_symbol,
        "by_timeframe": by_timeframe,
        "by_stage": by_stage,
        "loss_diagnosis_summary": {
            "total_losses": len(loss_records),
            "regime_all_stable_count": sum(1 for r in loss_records if r["regime_state"] == "STABLE"),
            "negative_cert_expectancy_count": sum(
                1 for r in loss_records if (r["cert_expectancy"] is not None and r["cert_expectancy"] < 0)
            ),
            "meta_below_threshold_count": sum(
                1 for r in loss_records if (r["meta_label_score"] is not None and r["meta_label_score"] < 0.56)
            ),
            "mtf_conflict_count": sum(
                1 for r in loss_records if (r["mtf_score"] is not None and r["mtf_score"] <= 0.34)
            ),
            "missing_ohlcv_visual_context_count": len(loss_records),
        },
        "loss_records": loss_records,
        "unsettled_records": unsettled_records,
    }


# ---------------------------------------------------------------------------
# Seção 4: Diagnóstico LOSS-por-LOSS OOS com os 10 contextos reais (Binance)
# ---------------------------------------------------------------------------
def diagnose_oos_win_loss_with_contexts(
    feats: dict[str, np.ndarray],
    preds: np.ndarray,
    y_ret_bps: np.ndarray,
    cost_bps: np.ndarray,
    oos_mask: np.ndarray,
    *,
    symbol: str,
    timeframe: str,
    period: str,
    delay: int,
    max_detailed_losses: int = 25,
) -> dict[str, Any]:
    """Classifica todas as barras OOS em WIN/LOSS/TIE/UNSETTLED/INSUFFICIENT_DATA e diagnostica cada LOSS."""
    n = len(y_ret_bps)
    counts = {
        "WIN_NET": 0,
        "WIN_GROSS_COST_LOSS": 0,
        "LOSS_DIRECTIONAL": 0,
        "TIE": 0,
        "UNSETTLED": 0,
        "INSUFFICIENT_DATA": 0,
    }
    loss_context_agg = {
        "total_directional_losses": 0,
        "in_r1_conflict": 0,
        "in_high_vol_regime": 0,
        "in_choppy_efficiency_lt_0_25": 0,
        "near_channel_extreme": 0,
        "in_r3_neutral_or_mixed": 0,
        "with_r5_divergence": 0,
        "with_r4_wait_flags_ge_2": 0,
        "with_dq_gap_or_zero_range": 0,
        "with_wide_spread_z_gt_1_5": 0,
    }
    detailed_losses: list[dict[str, Any]] = []

    for i in range(n):
        if not math.isfinite(y_ret_bps[i]):
            counts["UNSETTLED"] += 1
            continue
        if not oos_mask[i] or not math.isfinite(preds[i]) or not math.isfinite(cost_bps[i]):
            counts["INSUFFICIENT_DATA"] += 1
            continue

        sig = 1.0 if preds[i] >= 0.0 else -1.0
        gross = sig * y_ret_bps[i]
        net = gross - cost_bps[i]

        if gross == 0.0:
            counts["TIE"] += 1
            continue
        if gross > 0.0:
            if net > 0.0:
                counts["WIN_NET"] += 1
            else:
                counts["WIN_GROSS_COST_LOSS"] += 1
            continue

        # LOSS direcional
        counts["LOSS_DIRECTIONAL"] += 1
        loss_context_agg["total_directional_losses"] += 1

        r1_align = float(feats["r1_alignment_code"][i]) if math.isfinite(feats["r1_alignment_code"][i]) else 0.0
        vol_code = float(feats["r4_regime_vol_code"][i]) if math.isfinite(feats["r4_regime_vol_code"][i]) else 0.0
        eff = float(feats["reg_trend_efficiency_20"][i]) if math.isfinite(feats["reg_trend_efficiency_20"][i]) else np.nan
        ch_pos = float(feats["r2_channel_pos"][i]) if math.isfinite(feats["r2_channel_pos"][i]) else np.nan
        r3_st = float(feats["r3_structure_code"][i]) if math.isfinite(feats["r3_structure_code"][i]) else 0.0
        r5_div = float(feats["r5_divergence_count"][i]) if math.isfinite(feats["r5_divergence_count"][i]) else 0.0
        r4_wf = float(feats["r4_wait_flag_count"][i]) if math.isfinite(feats["r4_wait_flag_count"][i]) else 0.0
        dq_bad = (
            (feats["dq_gap_flag"][i] > 0.0 if math.isfinite(feats["dq_gap_flag"][i]) else False)
            or (feats["dq_zero_range_flag"][i] > 0.0 if math.isfinite(feats["dq_zero_range_flag"][i]) else False)
        )
        sp_z = float(feats["dq_spread_z20"][i]) if math.isfinite(feats["dq_spread_z20"][i]) else 0.0

        if r1_align == 0.0:
            loss_context_agg["in_r1_conflict"] += 1
        if vol_code > 0.0:
            loss_context_agg["in_high_vol_regime"] += 1
        if math.isfinite(eff) and eff < 0.25:
            loss_context_agg["in_choppy_efficiency_lt_0_25"] += 1
        if math.isfinite(ch_pos) and (ch_pos < 0.15 or ch_pos > 0.85):
            loss_context_agg["near_channel_extreme"] += 1
        if r3_st == 0.0:
            loss_context_agg["in_r3_neutral_or_mixed"] += 1
        if r5_div > 0.0:
            loss_context_agg["with_r5_divergence"] += 1
        if r4_wf >= 2.0:
            loss_context_agg["with_r4_wait_flags_ge_2"] += 1
        if dq_bad:
            loss_context_agg["with_dq_gap_or_zero_range"] += 1
        if sp_z > 1.5:
            loss_context_agg["with_wide_spread_z_gt_1_5"] += 1

        if len(detailed_losses) < max_detailed_losses:
            detailed_losses.append(
                {
                    "bar_index": int(i),
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "period": period,
                    "delay_bars": int(delay),
                    "predicted_dir": "BUY" if sig > 0 else "SELL",
                    "gross_pnl_bps": round(float(gross), 4),
                    "cost_bps": round(float(cost_bps[i]), 4),
                    "net_pnl_bps": round(float(net), 4),
                    "context_1_trend": {
                        "r1_alignment_code": r1_align,
                        "r2_channel_slope_bps": round(float(feats["r2_channel_slope_bps"][i]), 4) if math.isfinite(feats["r2_channel_slope_bps"][i]) else None,
                    },
                    "context_2_regime": {
                        "r4_regime_vol_code": vol_code,
                        "reg_trend_efficiency_20": round(eff, 4) if math.isfinite(eff) else None,
                    },
                    "context_3_volatility_rv20_bps": round(float(feats["rv_20_bps"][i]), 4) if math.isfinite(feats["rv_20_bps"][i]) else None,
                    "context_4_dist_ma_bps": {
                        "ema9": round(float(feats["r1_dist_ema9_bps"][i]), 4) if math.isfinite(feats["r1_dist_ema9_bps"][i]) else None,
                        "ema21": round(float(feats["r1_dist_ema21_bps"][i]), 4) if math.isfinite(feats["r1_dist_ema21_bps"][i]) else None,
                        "sma50": round(float(feats["r1_dist_sma50_bps"][i]), 4) if math.isfinite(feats["r1_dist_sma50_bps"][i]) else None,
                    },
                    "context_5_swings_structure": {
                        "r3_structure_code": r3_st,
                        "r3_bos_signal": float(feats["r3_bos_signal"][i]) if math.isfinite(feats["r3_bos_signal"][i]) else 0.0,
                    },
                    "context_6_channel_pos": round(ch_pos, 4) if math.isfinite(ch_pos) else None,
                    "context_7_delay_bars": int(delay),
                    "context_8_candle_quality": {
                        "dq_gap_flag": float(feats["dq_gap_flag"][i]),
                        "dq_zero_range_flag": float(feats["dq_zero_range_flag"][i]),
                        "dq_spread_z20": round(sp_z, 4),
                    },
                    "context_9_component_divergence": {
                        "r5_divergence_count": r5_div,
                        "r5_net_consensus": round(float(feats["r5_net_consensus"][i]), 4),
                    },
                    "context_10_abstention_conditions": {
                        "r4_wait_flag_count": r4_wf,
                        "recommend_wait": bool(r4_wf >= 2.0 or r5_div > 0.0 or sp_z > 1.5),
                    },
                }
            )

    return {
        "counts": counts,
        "loss_context_agg": loss_context_agg,
        "detailed_losses_sample": detailed_losses,
    }


# ---------------------------------------------------------------------------
# Seção 5: Valor da Abstenção (LOSSs evitados vs WINs descartados)
# ---------------------------------------------------------------------------
def evaluate_abstention_filters(
    feats: dict[str, np.ndarray],
    preds: np.ndarray,
    y_ret_bps: np.ndarray,
    cost_bps: np.ndarray,
    oos_mask: np.ndarray,
) -> list[dict[str, Any]]:
    """Avalia 6 filtros causais de abstenção comparando LOSSs evitados vs WINs descartados."""
    ok = oos_mask & np.isfinite(preds) & np.isfinite(y_ret_bps) & np.isfinite(cost_bps)
    n_total = int(np.sum(ok))
    if n_total < 20:
        return []

    sig = np.where(preds[ok] >= 0.0, 1.0, -1.0)
    gross = sig * y_ret_bps[ok]
    net = gross - cost_bps[ok]

    # Vetores de condição de abstenção (True = ABSTER / descartar previsão)
    r1_align = feats["r1_alignment_code"][ok]
    ch_pos = feats["r2_channel_pos"][ok]
    r3_st = feats["r3_structure_code"][ok]
    r4_wf = feats["r4_wait_flag_count"][ok]
    r5_div = feats["r5_divergence_count"][ok]
    vol_r = feats["reg_vol_ratio_10_60"][ok]
    sp_z = feats["dq_spread_z20"][ok]
    eff = feats["reg_trend_efficiency_20"][ok]

    filters = {
        "ABST_01_R1_CONFLICT": (r1_align == 0.0),
        "ABST_02_R2_EXTREME_CHANNEL": (np.isfinite(ch_pos) & ((ch_pos < 0.15) | (ch_pos > 0.85))),
        "ABST_03_R3_NO_STRUCTURE": (r3_st == 0.0),
        "ABST_04_R4_WAIT_FLAGS_GE_2": (r4_wf >= 2.0),
        "ABST_05_R5_DIVERGENCE": (r5_div > 0.0),
        "ABST_06_HIGH_VOL_OR_WIDE_SPREAD": ((np.isfinite(vol_r) & (vol_r > 1.5)) | (np.isfinite(sp_z) & (sp_z > 1.5))),
    }

    base_net_ev = float(np.mean(net))
    base_gross_wr = float(np.mean(gross > 0.0))

    results: list[dict[str, Any]] = []
    for fname, abstain_mask in filters.items():
        emit_mask = ~abstain_mask
        n_emit = int(np.sum(emit_mask))
        n_abst = int(np.sum(abstain_mask))
        coverage = n_emit / n_total

        # WINs descartados e LOSSs evitados (direcional bruto e líquido)
        wins_discarded_gross = int(np.sum(abstain_mask & (gross > 0.0)))
        losses_avoided_gross = int(np.sum(abstain_mask & (gross < 0.0)))
        wins_discarded_net = int(np.sum(abstain_mask & (net > 0.0)))
        losses_avoided_net = int(np.sum(abstain_mask & (net < 0.0)))

        # Benefício líquido do descarte: -mean(net[abstain]) * (n_abst / n_total)
        # Se as operações descartadas tinham EV líquido negativo, evitar traz benefício positivo;
        # porém só aprovamos se o conjunto EMITIDO tiver EV_LCB_95 > 0!
        discarded_mean_net = float(np.mean(net[abstain_mask])) if n_abst > 0 else 0.0
        if n_emit >= 20:
            emit_boot = moving_block_bootstrap_ci(net[emit_mask])
            emitted_wr = float(np.mean(gross[emit_mask] > 0.0))
            emitted_net_wr = float(np.mean(net[emit_mask] > 0.0))
            emitted_net_ev = emit_boot["mean"]
            emitted_net_lcb95 = emit_boot["lcb_95"]
            emitted_p_val = emit_boot["p_value"]
        else:
            emitted_wr = 0.0
            emitted_net_wr = 0.0
            emitted_net_ev = 0.0
            emitted_net_lcb95 = -999.0
            emitted_p_val = 1.0

        # Cobertura por regime (TRENDING vs CHOPPY via reg_trend_efficiency_20 >= 0.30)
        trending_mask = np.isfinite(eff) & (eff >= 0.30)
        choppy_mask = np.isfinite(eff) & (eff < 0.30)
        cov_trending = float(np.mean(emit_mask[trending_mask])) if int(np.sum(trending_mask)) > 0 else None
        cov_choppy = float(np.mean(emit_mask[choppy_mask])) if int(np.sum(choppy_mask)) > 0 else None

        results.append(
            {
                "filter_name": fname,
                "n_total": n_total,
                "n_emitted": n_emit,
                "n_abstained": n_abst,
                "coverage": round(coverage, 4),
                "coverage_trending": round(cov_trending, 4) if cov_trending is not None else None,
                "coverage_choppy": round(cov_choppy, 4) if cov_choppy is not None else None,
                "baseline_gross_wr": round(base_gross_wr, 4),
                "emitted_gross_wr": round(emitted_wr, 4),
                "error_rate_gross": round(1.0 - emitted_wr, 4) if n_emit >= 20 else None,
                "emitted_net_wr": round(emitted_net_wr, 4),
                "wins_discarded_gross": wins_discarded_gross,
                "losses_avoided_gross": losses_avoided_gross,
                "wins_discarded_net": wins_discarded_net,
                "losses_avoided_net": losses_avoided_net,
                "avoided_to_discarded_gross_ratio": round(
                    losses_avoided_gross / max(wins_discarded_gross, 1), 4
                ),
                "discarded_mean_net_bps": round(discarded_mean_net, 4),
                "baseline_net_ev_bps": round(base_net_ev, 4),
                "emitted_net_ev_bps": emitted_net_ev,
                "delta_emitted_net_ev_bps": round(emitted_net_ev - base_net_ev, 4) if n_emit >= 20 else None,
                "emitted_net_ev_lcb_95": emitted_net_lcb95,
                "emitted_p_value": emitted_p_val,
                "approved_ev_lcb_95_gt_0": bool(n_emit >= 20 and emitted_net_lcb95 > 0.0),
            }
        )

    return results


# ---------------------------------------------------------------------------
# Executor completo da Auditoria Frente T (reproduzível)
# ---------------------------------------------------------------------------
def load_pre_cutoff_futures_datasets() -> list[dict[str, Any]]:
    """Carrega os 6 datasets reais Binance CRYPTO_FUTURES com bookTicker L1 e 100% pré-cutoff."""
    specs = [
        ("BTCUSDT", "2024-01", "/workspace/gb107-front-h-data/processed/fut_btcusdt_book_2024.npz"),
        ("BTCUSDT", "2024-03", "/workspace/gb108-front-i-data/processed/fut_btcusdt_book_2024_03.npz"),
        ("ETHUSDT", "2024-01", "/workspace/gb108-front-i-data/processed/fut_ethusdt_book_2024_01.npz"),
        ("ETHUSDT", "2024-03", "/workspace/gb108-front-i-data/processed/fut_ethusdt_book_2024_03.npz"),
        ("SOLUSDT", "2024-01", "/workspace/gb108-front-i-data/processed/fut_solusdt_book_2024_01.npz"),
        ("SOLUSDT", "2024-03", "/workspace/gb108-front-i-data/processed/fut_solusdt_book_2024_03.npz"),
    ]
    loaded: list[dict[str, Any]] = []
    for symbol, period, path_str in specs:
        p = Path(path_str)
        if not p.exists():
            continue
        npz = np.load(p)
        close_ts = np.asarray(npz["close_ts"], dtype=np.float64)
        pre_mask = close_ts < DEV_CUTOFF_MS
        if int(np.sum(pre_mask)) == 0:
            continue
        data = {
            k: np.asarray(npz[k], dtype=np.float64)[pre_mask]
            for k in ("t", "close_ts", "o", "h", "l", "c", "v", "spread_bps")
        }
        loaded.append(
            {
                "domain": "CRYPTO_FUTURES",
                "symbol": symbol,
                "period": period,
                "path": path_str,
                "has_book": True,
                "n_bars_m1": int(len(data["c"])),
                "data": data,
            }
        )
    return loaded


def run_full_front_t_audit(
    *,
    union_obs_path: str = "/workspace/gb70-audit/union_obs.json",
    output_json_path: str | None = "/workspace/gb119-front-t-audit/results.json",
) -> dict[str, Any]:
    """Executa integralmente a auditoria da Frente T em dados reais autorizados pré-holdout."""
    datasets = load_pre_cutoff_futures_datasets()

    # 1. Teste de perturbação futura (zero leakage) em todos os datasets carregados
    leakage_checks = []
    for ds in datasets:
        chk = verify_zero_future_leakage(ds["data"], expected_step_ms=60_000)
        chk["symbol"] = ds["symbol"]
        chk["period"] = ds["period"]
        chk["domain"] = ds["domain"]
        leakage_checks.append(chk)

    # 2. Avaliação dos 10 conjuntos incrementais + 12 componentes R1-R5 + WIN/LOSS + Abstenção
    incremental_rows: list[dict[str, Any]] = []
    component_rows: list[dict[str, Any]] = []
    abstention_rows: list[dict[str, Any]] = []
    oos_win_loss_rows: list[dict[str, Any]] = []

    tf_map = (("M1", 1, 60_000), ("M5", 5, 300_000), ("M15", 15, 900_000))

    for ds in datasets:
        for tf_name, tf_bars, step_ms in tf_map:
            agg = aggregate_ohlcv_causal(ds["data"], tf_bars)
            c = agg["c"]
            n = len(c)
            if n < 120:
                incremental_rows.append(
                    {
                        "domain": ds["domain"],
                        "symbol": ds["symbol"],
                        "period": ds["period"],
                        "timeframe": tf_name,
                        "delay": 0,
                        "feature_set": "S01_BASELINE",
                        "status": "INSUFFICIENT_EVIDENCE",
                        "n_bars": int(n),
                    }
                )
                continue

            feats = extract_all_causal_features(
                agg["t"], agg["close_ts"], agg["o"], agg["h"], agg["l"], c, agg["v"],
                agg.get("spread_bps"), expected_step_ms=step_ms,
            )
            Xb = assemble_matrix(feats, BASELINE_FEATURE_NAMES)
            base_valid = np.all(np.isfinite(Xb), axis=1)

            for delay in (0, 1):
                shift = 1 + delay
                y_ret = np.full(n, np.nan, dtype=np.float64)
                cost_bps = np.full(n, np.nan, dtype=np.float64)
                if n > shift:
                    y_ret[:-shift] = ((c[shift:] - c[delay : n - 1]) / np.maximum(c[delay : n - 1], 1e-12)) * 10_000.0
                    sp = agg["spread_bps"]
                    cost_bps[:-shift] = np.clip(sp[delay : n - 1], 0.0, 500.0) + BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS

                # Baseline OOS
                base_preds, base_oos = purged_walk_forward_oos_predictions(Xb, y_ret)
                base_eval = evaluate_oos_pnl_series(base_preds, y_ret, cost_bps, base_oos)

                # Diagnóstico WIN/LOSS OOS no baseline (delay 0 e delay 1)
                wl_diag = diagnose_oos_win_loss_with_contexts(
                    feats, base_preds, y_ret, cost_bps, base_oos,
                    symbol=ds["symbol"], timeframe=tf_name, period=ds["period"], delay=delay,
                    max_detailed_losses=10,
                )
                oos_win_loss_rows.append(
                    {
                        "domain": ds["domain"],
                        "symbol": ds["symbol"],
                        "period": ds["period"],
                        "timeframe": tf_name,
                        "delay": delay,
                        **wl_diag,
                    }
                )

                # Valor da abstenção no baseline (delay 0 e delay 1)
                abst_list = evaluate_abstention_filters(feats, base_preds, y_ret, cost_bps, base_oos)
                for ar in abst_list:
                    abstention_rows.append(
                        {
                            "domain": ds["domain"],
                            "symbol": ds["symbol"],
                            "period": ds["period"],
                            "timeframe": tf_name,
                            "delay": delay,
                            **ar,
                        }
                    )

                # 10 conjuntos incrementais
                for set_name, extra_names in INCREMENTAL_FEATURE_SETS.items():
                    if not extra_names:
                        incremental_rows.append(
                            {
                                "domain": ds["domain"],
                                "symbol": ds["symbol"],
                                "period": ds["period"],
                                "timeframe": tf_name,
                                "delay": delay,
                                "feature_set": set_name,
                                "n_oos": base_eval["n_oos"],
                                "gross_wr": base_eval["gross_wr"],
                                "net_wr": base_eval["net_wr"],
                                "gross_ev_bps": base_eval["gross_ev_bps"],
                                "net_ev_bps": base_eval["net_ev_bps"],
                                "net_ev_lcb_95": base_eval["net_ev_lcb_95"],
                                "net_ev_ucb_95": base_eval["net_ev_ucb_95"],
                                "delta_net_ev_bps": 0.0,
                                "delta_net_ev_lcb_95": 0.0,
                                "delta_p_value": 1.0,
                                "redundancy": compute_redundancy_against_baseline(feats, [], base_valid),
                                "status": "BASELINE_REFERENCE",
                            }
                        )
                        continue

                    X_aug = assemble_matrix(feats, BASELINE_FEATURE_NAMES + extra_names)
                    aug_valid = base_valid & np.all(np.isfinite(X_aug), axis=1)
                    red = compute_redundancy_against_baseline(feats, extra_names, aug_valid)

                    aug_preds, aug_oos = purged_walk_forward_oos_predictions(X_aug, y_ret)
                    aug_eval = evaluate_oos_pnl_series(aug_preds, y_ret, cost_bps, aug_oos)

                    both = base_eval["ok_mask"] & aug_eval["ok_mask"]
                    if int(np.sum(both)) >= 20:
                        b_sig = np.where(base_preds[both] >= 0.0, 1.0, -1.0)
                        a_sig = np.where(aug_preds[both] >= 0.0, 1.0, -1.0)
                        delta_series = (a_sig - b_sig) * y_ret[both]
                        d_boot = moving_block_bootstrap_ci(delta_series)
                    else:
                        d_boot = {"mean": 0.0, "lcb_95": -999.0, "ucb_95": 999.0, "p_value": 1.0, "n": 0}

                    incremental_rows.append(
                        {
                            "domain": ds["domain"],
                            "symbol": ds["symbol"],
                            "period": ds["period"],
                            "timeframe": tf_name,
                            "delay": delay,
                            "feature_set": set_name,
                            "n_oos": aug_eval["n_oos"],
                            "gross_wr": aug_eval["gross_wr"],
                            "net_wr": aug_eval["net_wr"],
                            "gross_ev_bps": aug_eval["gross_ev_bps"],
                            "net_ev_bps": aug_eval["net_ev_bps"],
                            "net_ev_lcb_95": aug_eval["net_ev_lcb_95"],
                            "net_ev_ucb_95": aug_eval["net_ev_ucb_95"],
                            "delta_net_ev_bps": d_boot["mean"],
                            "delta_net_ev_lcb_95": d_boot["lcb_95"],
                            "delta_p_value": d_boot["p_value"],
                            "redundancy": red,
                            "status": "EVALUATED",
                        }
                    )

                # 12 componentes individuais R1–R5 (avaliados em delay=0 e delay=1)
                for comp_name, comp_cols in INDIVIDUAL_VISUAL_COMPONENTS.items():
                    X_c = assemble_matrix(feats, BASELINE_FEATURE_NAMES + comp_cols)
                    c_valid = base_valid & np.all(np.isfinite(X_c), axis=1)
                    red_c = compute_redundancy_against_baseline(feats, comp_cols, c_valid)
                    c_preds, c_oos = purged_walk_forward_oos_predictions(X_c, y_ret)
                    c_eval = evaluate_oos_pnl_series(c_preds, y_ret, cost_bps, c_oos)

                    both = base_eval["ok_mask"] & c_eval["ok_mask"]
                    if int(np.sum(both)) >= 20:
                        b_sig = np.where(base_preds[both] >= 0.0, 1.0, -1.0)
                        c_sig = np.where(c_preds[both] >= 0.0, 1.0, -1.0)
                        delta_c = (c_sig - b_sig) * y_ret[both]
                        dc_boot = moving_block_bootstrap_ci(delta_c)
                    else:
                        dc_boot = {"mean": 0.0, "lcb_95": -999.0, "ucb_95": 999.0, "p_value": 1.0, "n": 0}

                    component_rows.append(
                        {
                            "domain": ds["domain"],
                            "symbol": ds["symbol"],
                            "period": ds["period"],
                            "timeframe": tf_name,
                            "delay": delay,
                            "component": comp_name,
                            "n_oos": c_eval["n_oos"],
                            "gross_wr": c_eval["gross_wr"],
                            "net_ev_bps": c_eval["net_ev_bps"],
                            "net_ev_lcb_95": c_eval["net_ev_lcb_95"],
                            "delta_net_ev_bps": dc_boot["mean"],
                            "delta_net_ev_lcb_95": dc_boot["lcb_95"],
                            "delta_p_value": dc_boot["p_value"],
                            "redundancy": red_c,
                        }
                    )

    # 3. Correção de múltiplas hipóteses (BH/FDR e Bonferroni)
    eval_inc = [r for r in incremental_rows if r.get("status") == "EVALUATED"]
    inc_bh, inc_bonf = apply_bh_fdr_and_bonferroni([r["delta_p_value"] for r in eval_inc])
    for r, bh_ok, bonf_ok in zip(eval_inc, inc_bh, inc_bonf):
        r["bh_fdr_pass"] = bh_ok
        r["bonferroni_pass"] = bonf_ok
        r["approved"] = bool(bh_ok and bonf_ok and r["net_ev_lcb_95"] > 0.0 and r["delta_net_ev_lcb_95"] > 0.0)

    comp_bh, comp_bonf = apply_bh_fdr_and_bonferroni([r["delta_p_value"] for r in component_rows])
    for r, bh_ok, bonf_ok in zip(component_rows, comp_bh, comp_bonf):
        r["bh_fdr_pass"] = bh_ok
        r["bonferroni_pass"] = bonf_ok
        r["approved"] = bool(bh_ok and bonf_ok and r["net_ev_lcb_95"] > 0.0 and r["delta_net_ev_lcb_95"] > 0.0)

    abst_bh, abst_bonf = apply_bh_fdr_and_bonferroni([r["emitted_p_value"] for r in abstention_rows])
    for r, bh_ok, bonf_ok in zip(abstention_rows, abst_bh, abst_bonf):
        r["bh_fdr_pass"] = bh_ok
        r["bonferroni_pass"] = bonf_ok
        r["approved"] = bool(bh_ok and bonf_ok and r["approved_ev_lcb_95_gt_0"])

    # 4. Sumários agregados por conjunto (10), por componente (12) e por filtro de abstenção (6)
    def _summarize_incremental() -> list[dict[str, Any]]:
        out = []
        for sname in INCREMENTAL_FEATURE_SETS:
            rows = [r for r in incremental_rows if r.get("feature_set") == sname and "net_ev_bps" in r]
            if not rows:
                continue
            out.append(
                {
                    "feature_set": sname,
                    "n_cells": len(rows),
                    "mean_gross_wr": round(float(np.mean([r["gross_wr"] for r in rows])), 4),
                    "mean_net_ev_bps": round(float(np.mean([r["net_ev_bps"] for r in rows])), 4),
                    "mean_delta_net_ev_bps": round(float(np.mean([r["delta_net_ev_bps"] for r in rows])), 4),
                    "max_net_ev_lcb_95": round(float(np.max([r["net_ev_lcb_95"] for r in rows])), 4),
                    "mean_r2_vs_baseline": round(float(np.mean([r["redundancy"]["mean_r2_explained_by_baseline"] for r in rows])), 4),
                    "max_abs_corr_vs_baseline": round(float(np.max([r["redundancy"]["max_abs_corr_with_baseline"] for r in rows])), 4),
                    "bh_fdr_survivors": sum(1 for r in rows if r.get("bh_fdr_pass")),
                    "bonferroni_survivors": sum(1 for r in rows if r.get("bonferroni_pass")),
                    "ev_lcb_95_gt_0_survivors": sum(1 for r in rows if r["net_ev_lcb_95"] > 0.0),
                    "approved_count": sum(1 for r in rows if r.get("approved")),
                    "verdict": "APPROVED" if any(r.get("approved") for r in rows) else ("BASELINE_REFERENCE" if sname == "S01_BASELINE" else "REJECTED"),
                }
            )
        return out

    def _summarize_components() -> list[dict[str, Any]]:
        out = []
        for cname in INDIVIDUAL_VISUAL_COMPONENTS:
            rows = [r for r in component_rows if r["component"] == cname]
            if not rows:
                continue
            out.append(
                {
                    "component": cname,
                    "n_cells": len(rows),
                    "mean_gross_wr": round(float(np.mean([r["gross_wr"] for r in rows])), 4),
                    "mean_net_ev_bps": round(float(np.mean([r["net_ev_bps"] for r in rows])), 4),
                    "mean_delta_net_ev_bps": round(float(np.mean([r["delta_net_ev_bps"] for r in rows])), 4),
                    "max_net_ev_lcb_95": round(float(np.max([r["net_ev_lcb_95"] for r in rows])), 4),
                    "mean_r2_vs_baseline": round(float(np.mean([r["redundancy"]["mean_r2_explained_by_baseline"] for r in rows])), 4),
                    "max_abs_corr_vs_baseline": round(float(np.max([r["redundancy"]["max_abs_corr_with_baseline"] for r in rows])), 4),
                    "bh_fdr_survivors": sum(1 for r in rows if r.get("bh_fdr_pass")),
                    "bonferroni_survivors": sum(1 for r in rows if r.get("bonferroni_pass")),
                    "ev_lcb_95_gt_0_survivors": sum(1 for r in rows if r["net_ev_lcb_95"] > 0.0),
                    "approved_count": sum(1 for r in rows if r.get("approved")),
                    "verdict": "NEW_INFORMATION_CONFIRMED" if any(r.get("approved") for r in rows) else "REJECTED_NO_INCREMENTAL_NET_EDGE",
                }
            )
        return out

    def _summarize_abstention() -> list[dict[str, Any]]:
        out = []
        fnames = sorted({r["filter_name"] for r in abstention_rows})
        for fn in fnames:
            rows = [r for r in abstention_rows if r["filter_name"] == fn]
            p_a = [r for r in rows if r["period"] == "2024-01" and r["delta_emitted_net_ev_bps"] is not None]
            p_b = [r for r in rows if r["period"] == "2024-03" and r["delta_emitted_net_ev_bps"] is not None]
            out.append(
                {
                    "filter_name": fn,
                    "n_cells": len(rows),
                    "mean_coverage": round(float(np.mean([r["coverage"] for r in rows])), 4),
                    "mean_emitted_gross_wr": round(float(np.mean([r["emitted_gross_wr"] for r in rows])), 4),
                    "total_wins_discarded_gross": int(sum(r["wins_discarded_gross"] for r in rows)),
                    "total_losses_avoided_gross": int(sum(r["losses_avoided_gross"] for r in rows)),
                    "total_wins_discarded_net": int(sum(r["wins_discarded_net"] for r in rows)),
                    "total_losses_avoided_net": int(sum(r["losses_avoided_net"] for r in rows)),
                    "mean_emitted_net_ev_bps": round(float(np.mean([r["emitted_net_ev_bps"] for r in rows])), 4),
                    "max_emitted_net_ev_lcb_95": round(float(np.max([r["emitted_net_ev_lcb_95"] for r in rows])), 4),
                    "period_2024_01_mean_delta_bps": round(float(np.mean([r["delta_emitted_net_ev_bps"] for r in p_a])), 4) if p_a else None,
                    "period_2024_03_mean_delta_bps": round(float(np.mean([r["delta_emitted_net_ev_bps"] for r in p_b])), 4) if p_b else None,
                    "ev_lcb_95_gt_0_survivors": sum(1 for r in rows if r["approved_ev_lcb_95_gt_0"]),
                    "approved_count": sum(1 for r in rows if r.get("approved")),
                    "verdict": "APPROVED" if any(r.get("approved") for r in rows) else "REJECTED",
                }
            )
        return out

    # 5. Isolamento explícito dos 5 domínios (Seção 8)
    domain_status = {
        "CRYPTO_FUTURES": {
            "status": "INSUFFICIENT_EVIDENCE_NO_NET_EDGE",
            "cost_status": "KNOWN_REAL_BOOKTICKER_L1_PLUS_TAKER_8BPS",
            "datasets_used": [f"{d['symbol']}_{d['period']}" for d in datasets],
            "timeframes_evaluated": list(SUPPORTED_TIMEFRAMES),
            "approved_hypotheses": sum(1 for r in eval_inc if r.get("approved"))
            + sum(1 for r in component_rows if r.get("approved"))
            + sum(1 for r in abstention_rows if r.get("approved")),
            "transfer_allowed": False,
        },
        "CRYPTO_SPOT": {
            "status": "DATA_BLOCKED",
            "cost_status": "UNKNOWN_NO_HISTORICAL_L1_BOOK_AND_CACHE_POST_CUTOFF",
            "datasets_used": [],
            "timeframes_evaluated": [],
            "approved_hypotheses": 0,
            "transfer_allowed": False,
        },
        "FX_SPOT": {
            "status": "DATA_BLOCKED",
            "cost_status": "UNKNOWN_NO_HISTORICAL_L1_BOOK_OR_PRE_CUTOFF_SERIES",
            "datasets_used": [],
            "timeframes_evaluated": [],
            "approved_hypotheses": 0,
            "transfer_allowed": False,
        },
        "CONVENTIONAL_OTHER": {
            "status": "DATA_BLOCKED",
            "cost_status": "UNKNOWN_NO_HISTORICAL_L1_BOOK_OR_PRE_CUTOFF_SERIES",
            "datasets_used": [],
            "timeframes_evaluated": [],
            "approved_hypotheses": 0,
            "transfer_allowed": False,
        },
        "XGLOBAL_OTC": {
            "status": "DATA_BLOCKED",
            "cost_status": "UNKNOWN_INDEPENDENT_OF_XGLOBAL_NO_OHLCV_BOOK_SERIES",
            "datasets_used": ["union_obs.json (read-only veto log inventory only)"],
            "timeframes_evaluated": [],
            "approved_hypotheses": 0,
            "transfer_allowed": False,
        },
    }

    # 6. Diagnóstico union_obs.json (somente leitura)
    union_diag = (
        diagnose_union_observations_readonly(union_obs_path)
        if Path(union_obs_path).exists()
        else {"status": "FILE_NOT_FOUND"}
    )

    inc_summary = _summarize_incremental()
    comp_summary = _summarize_components()
    abst_summary = _summarize_abstention()

    # Lista consolidada de hipóteses aprovadas e rejeitadas (Seção 12 item 9)
    hypotheses_registry = []
    for item in inc_summary:
        if item["feature_set"] == "S01_BASELINE":
            continue
        hypotheses_registry.append(
            {
                "id": f"H_INC_{item['feature_set']}",
                "category": "INCREMENTAL_FEATURE_SET",
                "target": item["feature_set"],
                "status": item["verdict"],
                "ev_lcb_95_gt_0_survivors": item["ev_lcb_95_gt_0_survivors"],
                "bh_fdr_survivors": item["bh_fdr_survivors"],
                "bonferroni_survivors": item["bonferroni_survivors"],
                "reason": (
                    "Aprovada com EV_LCB_95 > 0 e sobrevivência múltipla."
                    if item["verdict"] == "APPROVED"
                    else "Rejeitada: nenhum par ativo/timeframe/atraso atingiu EV_LCB_95 > 0 líquido com sobrevivência BH/FDR e Bonferroni."
                ),
            }
        )
    for item in comp_summary:
        hypotheses_registry.append(
            {
                "id": f"H_VIS_{item['component']}",
                "category": "INDIVIDUAL_VISUAL_COMPONENT",
                "target": item["component"],
                "status": "APPROVED" if item["verdict"] == "NEW_INFORMATION_CONFIRMED" else "REJECTED",
                "ev_lcb_95_gt_0_survivors": item["ev_lcb_95_gt_0_survivors"],
                "bh_fdr_survivors": item["bh_fdr_survivors"],
                "bonferroni_survivors": item["bonferroni_survivors"],
                "reason": (
                    "Informação incremental líquida confirmada."
                    if item["verdict"] == "NEW_INFORMATION_CONFIRMED"
                    else "Rejeitada: sem incremento líquido sustentável com EV_LCB_95 > 0 sobre o baseline."
                ),
            }
        )
    for item in abst_summary:
        hypotheses_registry.append(
            {
                "id": f"H_ABST_{item['filter_name']}",
                "category": "ABSTENTION_FILTER",
                "target": item["filter_name"],
                "status": item["verdict"],
                "ev_lcb_95_gt_0_survivors": item["ev_lcb_95_gt_0_survivors"],
                "bh_fdr_survivors": 0,
                "bonferroni_survivors": 0,
                "reason": (
                    "Filtro de abstenção produziu EV_LCB_95 > 0 líquido."
                    if item["verdict"] == "APPROVED"
                    else "Rejeitada: mesmo após filtrar/abster, EV_LCB_95 líquido permanece <= 0 e descarta WINs relevantes."
                ),
            }
        )

    report = {
        "audit": "FRONT_T_INCREMENTAL_PREDICTIVE_INFORMATION_AUDIT",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "locks": FRONT_T_LOCK_STATE,
        "protocol": {
            "validation": "Purged Walk-Forward (5 folds, purge=3, embargo=5)",
            "bootstrap": "Moving Block Bootstrap (block_len=20, n_boot=1000, IC=95%, seed=20261226)",
            "multiple_testing": ["Benjamini-Hochberg FDR (q=0.05)", "Bonferroni (alpha=0.05/m)"],
            "delays_tested": [0, 1],
            "cost_model_crypto_futures": "real bookTicker L1 spread_bps + 8.0 bps taker roundtrip",
            "approval_criterion": "EV_LCB_95 > 0 + OOS independente + incremento significativo + zero leakage + estabilidade temporal + BH/FDR + Bonferroni",
            "dev_cutoff_ms": DEV_CUTOFF_MS,
            "holdout_accessed": False,
        },
        "feature_spec_catalog": FEATURE_SPEC_CATALOG,
        "future_perturbation_leakage_checks": leakage_checks,
        "all_zero_leakage": all(c["zero_leakage"] for c in leakage_checks),
        "incremental_sets_summary": inc_summary,
        "individual_visual_components_summary": comp_summary,
        "abstention_summary": abst_summary,
        "domain_isolation": domain_status,
        "union_obs_readonly_diagnosis": union_diag,
        "oos_win_loss_diagnosis_summary": {
            "total_evaluated_slices": len(oos_win_loss_rows),
            "counts_totals": {
                k: int(sum(r["counts"][k] for r in oos_win_loss_rows))
                for k in ("WIN_NET", "WIN_GROSS_COST_LOSS", "LOSS_DIRECTIONAL", "TIE", "UNSETTLED", "INSUFFICIENT_DATA")
            },
            "loss_context_totals": {
                k: int(sum(r["loss_context_agg"][k] for r in oos_win_loss_rows))
                for k in (
                    "total_directional_losses",
                    "in_r1_conflict",
                    "in_high_vol_regime",
                    "in_choppy_efficiency_lt_0_25",
                    "near_channel_extreme",
                    "in_r3_neutral_or_mixed",
                    "with_r5_divergence",
                    "with_r4_wait_flags_ge_2",
                    "with_dq_gap_or_zero_range",
                    "with_wide_spread_z_gt_1_5",
                )
            },
        },
        "hypotheses_registry": {
            "total_hypotheses": len(hypotheses_registry),
            "approved_count": sum(1 for h in hypotheses_registry if h["status"] == "APPROVED"),
            "rejected_count": sum(1 for h in hypotheses_registry if h["status"] == "REJECTED"),
            "items": hypotheses_registry,
        },
        "detailed": {
            "incremental_rows": incremental_rows,
            "component_rows": component_rows,
            "abstention_rows": abstention_rows,
            "oos_win_loss_rows": oos_win_loss_rows,
        },
    }

    if output_json_path:
        out_p = Path(output_json_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    return report
