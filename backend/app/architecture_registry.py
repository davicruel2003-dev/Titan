"""Ciclo 85: Registro Formal de Simplificacao Arquitetural e Arquitetura Minima Calibrada.

Classifica cada modulo do pipeline usando exatamente os 5 rotulos obrigatorios:
- RETAIN
- SIMPLIFY
- ISOLATE
- REMOVE_FROM_EXPERIMENTAL_PATH
- INSUFFICIENT_EVIDENCE

Nenhum modulo ou dado historico e apagado; toda retirada do caminho experimental e reversivel.
"""

from __future__ import annotations

from typing import Any, Mapping
import math

import numpy as np

from .regime_intelligence import BayesianOnlineChangePointDetector

MODULE_CLASSIFICATION_LABELS: tuple[str, ...] = (
    "RETAIN",
    "SIMPLIFY",
    "ISOLATE",
    "REMOVE_FROM_EXPERIMENTAL_PATH",
    "INSUFFICIENT_EVIDENCE",
)

# Classificacao formal baseada em evidencia empirica dos Ciclos 61-85 (dev < 43.586, 10 ativos OTC)
PIPELINE_MODULE_CLASSIFICATION: dict[str, dict[str, Any]] = {
    "1_candles_sync_guard": {
        "file": "backend/app/settlement_sync_audit.py",
        "classification": "RETAIN",
        "role": "Integridade de dados e sincronizacao de fechamento de candle",
        "rationale": "Eliminou 100% (25/25) dos LOSSes de erro_de_sincronizacao pre-Ciclo 53.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "2_settlement_verification": {
        "file": "backend/app/settlement_verification.py",
        "classification": "RETAIN",
        "role": "Matriz de proveniencia, importacao isolada de comprovantes e reconciliacao nao-destrutiva",
        "rationale": "Essencial para rastreabilidade e separacao entre resultado teorico e liquidacao oficial.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "3_causal_core_features": {
        "file": "backend/app/causal_edge_features.py",
        "classification": "SIMPLIFY",
        "role": "Features causais basicas de retorno, volatilidade e range OHLCV",
        "rationale": "Base causal suficiente; features redundantes (|r| >= 0.70 em 10-11 pares) devem ser podadas na arquitetura minima.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "4_stratified_calibration": {
        "file": "backend/app/stratified_calibration.py",
        "classification": "RETAIN",
        "role": "Calibracao hierarquica com shrinkage e monitoramento de alertas",
        "rationale": "Reduziu ECE em 61%-74% sem criar vazamento; essencial para probabilidades honestas (nao implica EV positivo).",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "5_bocpd_risk_control": {
        "file": "backend/app/regime_intelligence.py",
        "classification": "RETAIN",
        "role": "Controle causal de confiabilidade/risco por deteccao de mudanca de regime (BOCPD)",
        "rationale": "Vetou 2.45%-2.99% das janelas mais instaveis com baixo falso alerta; mantido estritamente como controle de risco.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "6_explainable_abstention": {
        "file": "backend/app/engine_pipeline.py",
        "classification": "RETAIN",
        "role": "Sistema fail-closed de abstencao explicavel com trilha SHA-256",
        "rationale": "Garante decisao AGUARDAR auditavel quando qualquer trava de integridade ou EV falha.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "7_market_regime_hmm": {
        "file": "backend/app/hmm.py",
        "classification": "REMOVE_FROM_EXPERIMENTAL_PATH",
        "role": "HMM direcional 2/3 estados",
        "rationale": "LOO sem HMM obteve WR igual ou superior em M1/M5; AUC direcional 0.499-0.509; redundante com volatilidade + BOCPD.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "8_mtf_confluence": {
        "file": "backend/app/mtf_confluence.py",
        "classification": "REMOVE_FROM_EXPERIMENTAL_PATH",
        "role": "Confluencia multi-timeframe fechada",
        "rationale": "Ganho incremental de apenas +0.06 pp a +0.29 pp, mantendo EV80 ~ -0.095; LOO sem MTF foi superior em M15.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "9_market_pattern_engine": {
        "file": "backend/app/market_pattern_engine.py",
        "classification": "REMOVE_FROM_EXPERIMENTAL_PATH",
        "role": "Motor de 9 padroes causais de candle",
        "rationale": "Todos os 9 padroes ficaram em 49.65%-50.24% OOS (EV80 -0.1064 a -0.0957), sem edge direcional.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "10_consensus_optimizer": {
        "file": "backend/app/consensus_optimizer.py",
        "classification": "SIMPLIFY",
        "role": "Agregador de consenso e deteccao de colapso de cobertura",
        "rationale": "Manter apenas a deteccao de colapso de cobertura; remover votacao multi-motor redundante do caminho minimo.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "11_meta_labeling": {
        "file": "backend/app/meta_labeling.py",
        "classification": "ISOLATE",
        "role": "Meta-labeling secundario",
        "rationale": "Sem vantagem economica comprovada sobre baseline linear calibrado; mantido isolado apenas para pesquisa.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "12_loss_analyzer": {
        "file": "backend/app/loss_analyzer.py",
        "classification": "ISOLATE",
        "role": "Auditoria forense de 10 categorias de LOSS",
        "rationale": "Excelente ferramenta de diagnostico offline (identificou 25/25 erros de sync); nao gera sinal direcional (AUC 0.500).",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "13_cross_asset_coupling": {
        "file": "backend/app/cross_asset_latency.py",
        "classification": "REMOVE_FROM_EXPERIMENTAL_PATH",
        "role": "Acoplamento defasado entre ativos (k >= 1, k >= 2)",
        "rationale": "Indistinguivel do controle permutado temporalmente (50.05% vs 49.95% em M1).",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "14_ohlcv_microstructure": {
        "file": "backend/app/cross_asset_latency.py",
        "classification": "INSUFFICIENT_EVIDENCE",
        "role": "Features causais de microestrutura OHLCV",
        "rationale": "Ablacao variou WR em -0.33 pp a +0.07 pp; OHLCV nao reconstroi livro de ofertas real.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "15_temporal_split_conformal": {
        "file": "backend/app/probabilistic_forecast.py",
        "classification": "ISOLATE",
        "role": "Conformal temporal 3-classes",
        "rationale": "Reduziu cobertura para 11.2%-57.3% sem elevar EV80 acima de zero; util apenas como diagnostico de incerteza.",
        "reversible": True,
        "historical_files_deleted": False,
    },
    "16_latency_asymmetry_auditor": {
        "file": "backend/app/cross_asset_latency.py",
        "classification": "INSUFFICIENT_EVIDENCE",
        "role": "Auditoria de assimetria por latencia",
        "rationale": "arrival_time ausente nos CSVs historicos; apenas 45 observacoes WIN/LOSS com p_perm=0.53.",
        "reversible": True,
        "historical_files_deleted": False,
    },
}


def get_architecture_classification_summary() -> dict[str, Any]:
    counts: dict[str, int] = {label: 0 for label in MODULE_CLASSIFICATION_LABELS}
    for info in PIPELINE_MODULE_CLASSIFICATION.values():
        lbl = str(info["classification"])
        if lbl not in counts:
            raise ValueError(f"Rotulo de classificacao invalido: {lbl}")
        counts[lbl] += 1
    return {
        "total_modules": len(PIPELINE_MODULE_CLASSIFICATION),
        "counts_by_label": counts,
        "all_reversible": all(bool(v["reversible"]) for v in PIPELINE_MODULE_CLASSIFICATION.values()),
        "historical_files_deleted": any(bool(v["historical_files_deleted"]) for v in PIPELINE_MODULE_CLASSIFICATION.values()),
        "modules": PIPELINE_MODULE_CLASSIFICATION,
    }


def extract_minimal_causal_features(
    open_arr: np.ndarray,
    high_arr: np.ndarray,
    low_arr: np.ndarray,
    close_arr: np.ndarray,
) -> np.ndarray:
    """Extrai 4 features causais nao-redundantes de OHLCV (zero lookahead).

    Colunas: [ret_1, ret_3, vol_10, body_range_ratio].
    """
    o = np.asarray(open_arr, dtype=float)
    h = np.asarray(high_arr, dtype=float)
    l = np.asarray(low_arr, dtype=float)
    c = np.asarray(close_arr, dtype=float)
    n = len(c)
    feats = np.zeros((n, 4), dtype=float)
    if n == 0:
        return feats

    safe_c = np.where(c > 0.0, c, np.nan)
    log_c = np.log(safe_c)
    ret_1 = np.zeros(n, dtype=float)
    ret_3 = np.zeros(n, dtype=float)
    if n > 1:
        ret_1[1:] = np.nan_to_num(log_c[1:] - log_c[:-1], nan=0.0, posinf=0.0, neginf=0.0)
    if n > 3:
        ret_3[3:] = np.nan_to_num(log_c[3:] - log_c[:-3], nan=0.0, posinf=0.0, neginf=0.0)

    vol_10 = np.zeros(n, dtype=float)
    for i in range(1, n):
        start = max(0, i - 9)
        vol_10[i] = float(np.std(ret_1[start : i + 1]))

    rng = np.maximum(h - l, 1e-12)
    body_ratio = np.clip((c - o) / rng, -1.0, 1.0)
    body_ratio = np.nan_to_num(body_ratio, nan=0.0, posinf=0.0, neginf=0.0)

    feats[:, 0] = ret_1
    feats[:, 1] = ret_3
    feats[:, 2] = vol_10
    feats[:, 3] = body_ratio
    return feats


class MinimalCalibratedArchitecture:
    """Arquitetura minima reversivel: features causais + controle de risco BOCPD + calibracao honesta.

    Nunca habilita execucao real (REAL_ORDERS=0, LIVE_EXECUTION=DISABLED) e retorna AGUARDAR por padrao.
    """

    REAL_ORDERS: int = 0
    LIVE_EXECUTION: str = "DISABLED"

    def __init__(
        self,
        *,
        payout: float = 0.80,
        bocpd_threshold: float = 0.35,
        min_ev_lcb: float = 0.0,
    ) -> None:
        self.payout = float(payout)
        self.bocpd_threshold = float(bocpd_threshold)
        self.min_ev_lcb = float(min_ev_lcb)
        self._bocpd = BayesianOnlineChangePointDetector()

    def evaluate_single(
        self,
        *,
        prob_up_calibrated: float,
        ev_lcb: float,
        recent_returns: np.ndarray,
        calibration_reliable: bool = True,
        settlement_verified: bool = False,
    ) -> dict[str, Any]:
        """Avalia decisao fail-closed da arquitetura minima."""
        p_up = float(prob_up_calibrated)
        if not math.isfinite(p_up) or p_up < 0.0 or p_up > 1.0:
            return {
                "decision": "AGUARDAR",
                "abstain": True,
                "reasons": ["INVALID_CALIBRATED_PROBABILITY"],
                "real_orders": self.REAL_ORDERS,
                "live_execution": self.LIVE_EXECUTION,
            }

        reasons: list[str] = []
        bocpd_prob = 0.0
        if len(recent_returns) >= 5:
            out = self._bocpd.evaluate_series(np.asarray(recent_returns, dtype=float))
            bocpd_prob = float(out["change_point_prob"][-1]) if len(out["change_point_prob"]) else 0.0
            if bocpd_prob >= self.bocpd_threshold:
                reasons.append("UNSTABLE_REGIME_BOCPD")

        if not calibration_reliable:
            reasons.append("INSUFFICIENT_CALIBRATION")
        if not settlement_verified:
            reasons.append("BROKER_RECEIPT_MISSING")
        if not math.isfinite(ev_lcb) or float(ev_lcb) <= self.min_ev_lcb:
            reasons.append("NEGATIVE_OR_ZERO_EV_LCB")

        abstain = len(reasons) > 0
        direction = "AGUARDAR" if abstain else ("COMPRA" if p_up >= 0.5 else "VENDA")
        p_dir = max(p_up, 1.0 - p_up)
        ev_net = p_dir * self.payout - (1.0 - p_dir)

        return {
            "decision": direction,
            "abstain": abstain,
            "reasons": reasons,
            "prob_up_calibrated": round(p_up, 6),
            "ev_net": round(ev_net, 6),
            "ev_lcb": round(float(ev_lcb), 6) if math.isfinite(ev_lcb) else None,
            "bocpd_cp_prob": round(bocpd_prob, 6),
            "real_orders": self.REAL_ORDERS,
            "live_execution": self.LIVE_EXECUTION,
        }


# =====================================================================
# CICLOS 96-97 — PERFIL EXPERIMENTAL OFFLINE SIMPLIFICADO (PADRAO)
# =====================================================================

DEFAULT_OFFLINE_ALLOWED_LABELS: tuple[str, ...] = ("RETAIN", "SIMPLIFY")

# Rotulos explicitos de auditoria do perfil experimental offline.
EXPERIMENTAL_PROFILE_MINIMAL_FROZEN: str = "MINIMAL_FROZEN_BASELINE"
EXPERIMENTAL_PROFILE_LEGACY_FULL: str = "LEGACY_FULL_NOT_FOR_CERTIFICATION"


def experimental_profile_label(include_removed: bool) -> str:
    """Rotula o perfil: legado completo (opt-in) nunca e o baseline congelado."""
    return EXPERIMENTAL_PROFILE_LEGACY_FULL if bool(include_removed) else EXPERIMENTAL_PROFILE_MINIMAL_FROZEN


def resolve_offline_experimental_modules(
    *,
    include_removed: bool = False,
    include_isolated: bool = False,
    include_insufficient_evidence: bool = False,
) -> dict[str, Any]:
    """Resolve quais modulos participam do caminho experimental offline padrao.

    Por padrao, ignora modulos marcados como REMOVE_FROM_EXPERIMENTAL_PATH, ISOLATE e
    INSUFFICIENT_EVIDENCE. Tudo permanece 100% reversivel via flags explicitas.
    """
    allowed: set[str] = set(DEFAULT_OFFLINE_ALLOWED_LABELS)
    if include_removed:
        allowed.add("REMOVE_FROM_EXPERIMENTAL_PATH")
    if include_isolated:
        allowed.add("ISOLATE")
    if include_insufficient_evidence:
        allowed.add("INSUFFICIENT_EVIDENCE")

    active_modules: dict[str, dict[str, Any]] = {}
    skipped_modules: dict[str, dict[str, Any]] = {}
    for name, meta in PIPELINE_MODULE_CLASSIFICATION.items():
        if str(meta["classification"]) in allowed:
            active_modules[name] = meta
        else:
            skipped_modules[name] = meta

    return {
        "profile": "SIMPLIFIED_DEFAULT" if not (include_removed or include_isolated or include_insufficient_evidence) else "CUSTOM_OPT_IN",
        "experimental_profile": experimental_profile_label(include_removed),
        "include_removed": bool(include_removed),
        "include_isolated": bool(include_isolated),
        "include_insufficient_evidence": bool(include_insufficient_evidence),
        "active_count": len(active_modules),
        "skipped_count": len(skipped_modules),
        "active_modules": list(active_modules.keys()),
        "skipped_modules": list(skipped_modules.keys()),
        "reversible": True,
        "historical_files_deleted": False,
    }


def run_simplified_offline_profile(
    open_arr: np.ndarray,
    high_arr: np.ndarray,
    low_arr: np.ndarray,
    close_arr: np.ndarray,
    *,
    include_removed: bool = False,
    payout: float = 0.80,
    bocpd_threshold: float = 0.35,
    settlement_verified: bool = False,
    prob_up_calibrated: float = 0.50,
    ev_lcb: float = -0.10,
) -> dict[str, Any]:
    """Executa o perfil offline simplificado (features causais + BOCPD + decisao fail-closed).

    Nunca executa ordens reais (REAL_ORDERS=0, LIVE_EXECUTION=DISABLED).
    """
    import time

    t0 = time.perf_counter()
    resolved = resolve_offline_experimental_modules(include_removed=include_removed)
    feats = extract_minimal_causal_features(open_arr, high_arr, low_arr, close_arr)
    n_bars = int(feats.shape[0])
    recent_returns = feats[:, 0]

    arch = MinimalCalibratedArchitecture(
        payout=payout,
        bocpd_threshold=bocpd_threshold,
    )
    decision_payload = arch.evaluate_single(
        prob_up_calibrated=prob_up_calibrated,
        ev_lcb=ev_lcb,
        recent_returns=recent_returns[-min(n_bars, 250):] if n_bars > 0 else np.zeros(0, dtype=float),
        calibration_reliable=True,
        settlement_verified=settlement_verified,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    ms_per_10k = (elapsed_ms / max(n_bars, 1)) * 10_000.0

    return {
        "profile": resolved["profile"],
        "experimental_profile": resolved["experimental_profile"],
        "module_resolution": resolved,
        "n_bars": n_bars,
        "feature_dim": int(feats.shape[1]),
        "elapsed_ms": round(elapsed_ms, 4),
        "ms_per_10k_bars": round(ms_per_10k, 4),
        "decision_payload": decision_payload,
        "real_orders": MinimalCalibratedArchitecture.REAL_ORDERS,
        "live_execution": MinimalCalibratedArchitecture.LIVE_EXECUTION,
    }
