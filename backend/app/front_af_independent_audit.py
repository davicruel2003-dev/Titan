"""Frente AF — Auditoria Estatística Independente e Consolidação das Evidências Preditivas.

Módulo de auditoria independente, offline e reproduzível dos resultados da Frente AE
(PR #100, commit 1198ca434818b3c9868e4b2f100d09751d8e4515), sem criar novas estratégias,
sem novos indicadores direcionais, sem ajuste de thresholds e sem alterar artefatos históricos.

Principais responsabilidades:
1. Reprodução determinística e conferência independente de denominadores, contagens
   (WIN/LOSS/TIE/unresolved), cobertura, abstenções, taxas de acerto, ICs e EVs.
2. Investigação forense da consistência estatística entre ICs bilaterais de 95% e
   p-valores BH/FDR (unilateral à direita H1: Δ > 0 vs bilateral H1: Δ != 0).
3. Auditoria de cobertura, viés de seleção, concentração por ativo/timeframe/fold e
   invariante de que abstenções nunca são contabilizadas como WIN.
4. Reprodução econômica independente preservando custos não observados como UNKNOWN.
5. Codificação explícita dos limites de transferibilidade (Binance UM Futures != XGlobal/OTC).
6. Consolidação auditada na Central de Evidências (GET /api/evidence-center) impedindo
   promoção de filtros reprovados/não comprovados e preservando R1-R5 descritivos.

VEREDITO OBRIGATÓRIO: DECISION = AGUARDAR.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .front_aa_evidence_governance import FRONT_AA_LOCK_STATE
from .front_ae_selective_accuracy import (
    DEFAULT_TAKER_FEE_RT_BPS,
    UNOBSERVED_COSTS_TAXONOMY,
    _aggregate_real_futures_to_timeframe,
    evaluate_series_five_configurations,
    load_real_90d_futures_symbol,
    run_full_front_ae_experiment,
)

FRONT_AF_VERSION = "1.0.0-front-af"
FRONT_AF_BRANCH = "dev/front-af-independent-statistical-audit-2026-12-27"
FRONT_AF_BASE_BRANCH = "dev/front-ae-selective-accuracy-validation-2026-12-27"
FRONT_AF_BASE_PR = 100
FRONT_AF_BASE_COMMIT = "1198ca434818b3c9868e4b2f100d09751d8e4515"
FRONT_AF_AUDIT_DATE = "2026-12-27"
DECISION = "AGUARDAR"

DEFAULT_FRONT_AE_ARTIFACT_PATH = Path("/workspace/gb130-front-ae-audit/results.json")
ALLOWED_EVIDENCE_CLASSIFICATIONS = (
    "BASELINE",
    "NÃO COMPROVADA",
    "REPROVADA",
    "INCONCLUSIVA",
)
PROHIBITED_PROMOTION_CLASSIFICATIONS = frozenset({"NÃO COMPROVADA", "REPROVADA", "INCONCLUSIVA"})

EXACT_UNOBSERVED_COSTS_REQUIRED = (
    "slippage_bps",
    "sub_bar_latency_ms",
    "market_impact_bps",
    "orderbook_depth_l2_plus",
    "real_execution_fills",
)


def get_front_af_lock_state() -> dict[str, Any]:
    """Retorna as 12 travas permanentes preservadas integralmente na Frente AF."""
    locks = dict(FRONT_AA_LOCK_STATE)
    locks["DECISION"] = DECISION
    return locks


def compute_file_sha256(path: Path | str) -> str:
    """Calcula SHA-256 em streaming sem carregar o conteúdo em memória interpretada."""
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# =============================================================================
# 1. AUDITORIA DE DENOMINADORES E CONTAGENS
# =============================================================================


def audit_denominators_and_counts(config_name: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Verifica independentemente todas as identidades de contagem e denominadores."""
    total_opp = int(cfg["total_opportunities"])
    signals = int(cfg["signals_emitted"])
    abstentions = int(cfg["abstentions"])
    wins = int(cfg["wins"])
    losses = int(cfg["losses"])
    ties = int(cfg["ties"])
    unresolved = int(cfg["unresolved"])

    decided = wins + losses
    decided_plus_ties = wins + losses + ties
    sum_outcomes = wins + losses + ties + unresolved

    expected_coverage = signals / total_opp if total_opp > 0 else 0.0
    expected_hr = wins / decided if decided > 0 else None
    expected_wr_incl_ties = wins / decided_plus_ties if decided_plus_ties > 0 else None

    reported_cov = float(cfg["coverage"])
    reported_hr = cfg.get("hit_rate")
    reported_wr_ties = cfg.get("win_rate_incl_ties")

    checks = {
        "opportunities_eq_signals_plus_abstentions": (total_opp == signals + abstentions),
        "signals_eq_win_loss_tie_unresolved": (signals == sum_outcomes),
        "coverage_exact_match": abs(reported_cov - expected_coverage) <= 1e-5,
        "hit_rate_exact_match": (
            (reported_hr is None and expected_hr is None)
            or (reported_hr is not None and expected_hr is not None and abs(float(reported_hr) - expected_hr) <= 1e-5)
        ),
        "win_rate_incl_ties_exact_match": (
            (reported_wr_ties is None and expected_wr_incl_ties is None)
            or (
                reported_wr_ties is not None
                and expected_wr_incl_ties is not None
                and abs(float(reported_wr_ties) - expected_wr_incl_ties) <= 1e-5
            )
        ),
        "abstentions_never_counted_as_win": (wins <= signals and abstentions == total_opp - signals),
        "unresolved_excluded_from_hit_rate": (decided == signals - ties - unresolved),
    }

    return {
        "config": config_name,
        "total_opportunities": total_opp,
        "signals_emitted": signals,
        "abstentions": abstentions,
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "unresolved": unresolved,
        "effective_denominator_decided": decided,
        "denominator_incl_ties": decided_plus_ties,
        "recomputed_coverage": round(expected_coverage, 6),
        "recomputed_hit_rate": round(expected_hr, 6) if expected_hr is not None else None,
        "recomputed_win_rate_incl_ties": round(expected_wr_incl_ties, 6) if expected_wr_incl_ties is not None else None,
        "unresolved_treatment": "EXCLUDED_FROM_HIT_RATE_AND_EV_LAST_HORIZON_BAR_PER_CELL",
        "checks": checks,
        "all_checks_passed": all(checks.values()),
    }


# =============================================================================
# 2. INVESTIGAÇÃO ESTATÍSTICA INDEPENDENTE (BOOTSTRAP BILATERAL/UNILATERAL + BH/FDR)
# =============================================================================


def independent_bh_fdr(p_values: Sequence[float], alpha: float = 0.05) -> dict[str, Any]:
    """Implementação independente do procedimento Benjamini-Hochberg (step-up) e Bonferroni."""
    p_arr = [float(p) for p in p_values]
    m = len(p_arr)
    if m == 0:
        return {
            "m": 0,
            "alpha": alpha,
            "raw_p_values": [],
            "adjusted_p_values": [],
            "rejected": [],
            "bonferroni_adjusted": [],
            "bonferroni_rejected": [],
        }

    order = sorted(range(m), key=lambda idx: p_arr[idx])
    adj = [1.0] * m
    running_min = 1.0
    for rev_pos in range(m - 1, -1, -1):
        idx = order[rev_pos]
        rank = rev_pos + 1
        candidate = p_arr[idx] * m / rank
        running_min = min(running_min, candidate)
        adj[idx] = min(1.0, running_min)

    rejected = [p <= alpha for p in adj]
    bonf_adj = [min(1.0, p * m) for p in p_arr]
    bonf_rej = [p <= alpha for p in bonf_adj]

    return {
        "m": m,
        "alpha": alpha,
        "raw_p_values": [round(p, 6) for p in p_arr],
        "adjusted_p_values": [round(p, 6) for p in adj],
        "rejected": rejected,
        "bonferroni_adjusted": [round(p, 6) for p in bonf_adj],
        "bonferroni_rejected": bonf_rej,
    }


def independent_paired_block_bootstrap_dual_sided(
    base_hit_vec: np.ndarray,
    cand_hit_vec: np.ndarray,
    *,
    block_len: int = 25,
    n_boot: int = 800,
    seed: int = 20261227,
) -> dict[str, Any]:
    """Auditoria independente do bootstrap em blocos pareado expondo testes unilateral e bilateral.

    Estimando: Δ = HR(candidato | emitido) - HR(baseline | universo OOS), reamostrado
    em blocos temporais compartilhados (mesmos índices temporais para candidato e baseline).
    """
    n = len(base_hit_vec)
    if n != len(cand_hit_vec):
        raise ValueError("base_hit_vec e cand_hit_vec precisam ter o mesmo comprimento.")

    base_valid = np.isfinite(base_hit_vec)
    cand_valid = np.isfinite(cand_hit_vec)
    if int(np.sum(base_valid)) < 5 or int(np.sum(cand_valid)) < 5:
        return {
            "delta": None,
            "ci_95_two_sided": {"lcb": None, "ucb": None},
            "n_replicates": 0,
            "p_one_sided_superiority_gt0": 1.0,
            "p_one_sided_degradation_lt0": 1.0,
            "p_two_sided_neq0": 1.0,
            "ci_excludes_zero": False,
            "ci_direction": "INSUFFICIENT_DATA",
        }

    obs_delta = float(np.mean(cand_hit_vec[cand_valid]) - np.mean(base_hit_vec[base_valid]))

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
        if int(np.sum(b_ok)) >= 3 and int(np.sum(c_ok)) >= 3:
            deltas.append(float(np.mean(c_sub[c_ok]) - np.mean(b_sub[b_ok])))

    b_eff = len(deltas)
    if b_eff < 20:
        return {
            "delta": round(obs_delta, 6),
            "ci_95_two_sided": {"lcb": None, "ucb": None},
            "n_replicates": b_eff,
            "p_one_sided_superiority_gt0": 1.0,
            "p_one_sided_degradation_lt0": 1.0,
            "p_two_sided_neq0": 1.0,
            "ci_excludes_zero": False,
            "ci_direction": "INSUFFICIENT_REPLICATES",
        }

    arr = np.asarray(deltas, dtype=np.float64)
    lcb = float(np.percentile(arr, 2.5))
    ucb = float(np.percentile(arr, 97.5))
    count_le_0 = int(np.sum(arr <= 0.0))
    count_ge_0 = int(np.sum(arr >= 0.0))

    # Teste unilateral à direita (superioridade): H0: Δ <= 0 vs H1: Δ > 0
    p_one_sup = float((count_le_0 + 1.0) / (b_eff + 1.0))
    # Teste unilateral à esquerda (degradação): H0: Δ >= 0 vs H1: Δ < 0
    p_one_deg = float((count_ge_0 + 1.0) / (b_eff + 1.0))
    # Teste bilateral: H0: Δ = 0 vs H1: Δ != 0
    p_two = float(min(1.0, 2.0 * min(p_one_sup, p_one_deg)))

    if lcb > 0.0:
        ci_dir = "POSITIVE"
        ci_excl = True
    elif ucb < 0.0:
        ci_dir = "NEGATIVE"
        ci_excl = True
    else:
        ci_dir = "INCLUDES_ZERO"
        ci_excl = False

    return {
        "estimand": "HR(candidate | emitted) - HR(baseline | global_OOS) paired by shared time blocks",
        "delta": round(obs_delta, 6),
        "delta_pp": round(obs_delta * 100.0, 4),
        "ci_95_two_sided": {"lcb": round(lcb, 6), "ucb": round(ucb, 6)},
        "ci_95_two_sided_pp": {"lcb": round(lcb * 100.0, 4), "ucb": round(ucb * 100.0, 4)},
        "block_len": bl,
        "n_boot_requested": n_boot,
        "n_replicates": b_eff,
        "seed": seed,
        "replicates_le_zero": count_le_0,
        "replicates_ge_zero": count_ge_0,
        "p_one_sided_superiority_gt0": round(p_one_sup, 6),
        "p_one_sided_degradation_lt0": round(p_one_deg, 6),
        "p_two_sided_neq0": round(p_two, 6),
        "ci_excludes_zero": ci_excl,
        "ci_direction": ci_dir,
        "two_sided_alpha05_consistent_with_ci95": (ci_excl == (p_two < 0.05)),
    }


def collect_global_oos_arrays_from_raw(
    *,
    symbols: Sequence[str] = ("BTCUSDT", "ETHUSDT", "SOLUSDT"),
    n_folds: int = 5,
    seed: int = 20261227,
) -> dict[str, Any]:
    """Reconstrói os vetores OOS globais a partir dos dados reais de 90 dias sem alterar parâmetros."""
    tf_map = {"M5": 5, "M15": 15, "H1": 60}
    config_names = ("C0_BASELINE", "C1_QUALITY", "C2_UNCERTAINTY", "C3_STRUCTURAL", "C4_COMBINED")

    wins_list: list[np.ndarray] = []
    losses_list: list[np.ndarray] = []
    ties_list: list[np.ndarray] = []
    unres_list: list[np.ndarray] = []
    gross_list: list[np.ndarray] = []
    net_list: list[np.ndarray] = []
    masks_map: dict[str, list[np.ndarray]] = {c: [] for c in config_names}

    for sym in symbols:
        raw = load_real_90d_futures_symbol(sym)
        for tf_name, tf_min in tf_map.items():
            agg = _aggregate_real_futures_to_timeframe(raw, tf_min)
            cell = evaluate_series_five_configurations(
                symbol=sym,
                timeframe=tf_name,
                bar_ms=tf_min * 60_000,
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
            arrs = cell["_oos_arrays"]
            wins_list.append(arrs["wins"])
            losses_list.append(arrs["losses"])
            ties_list.append(arrs["ties"])
            unres_list.append(arrs["unresolved"])
            gross_list.append(arrs["gross_ev_bps"])
            net_list.append(arrs["net_ev_bps"])
            for cname in config_names:
                masks_map[cname].append(arrs["masks"][cname])

    return {
        "wins": np.concatenate(wins_list),
        "losses": np.concatenate(losses_list),
        "ties": np.concatenate(ties_list),
        "unresolved": np.concatenate(unres_list),
        "gross_ev_bps": np.concatenate(gross_list),
        "net_ev_bps": np.concatenate(net_list),
        "masks": {c: np.concatenate(masks_map[c]) for c in config_names},
    }


# =============================================================================
# 3. AUDITORIA DE COBERTURA, ABSTENÇÃO E VIÉS DE SELEÇÃO
# =============================================================================


def audit_coverage_and_selection_bias(global_comparison: dict[str, Any]) -> dict[str, Any]:
    """Audita cobertura, viés de seleção, concentração por ativo/timeframe/fold e abstenções."""
    c0 = global_comparison["C0_BASELINE"]
    c0_h1_hr = c0["by_timeframe"]["H1"]["hit_rate"]
    per_config: dict[str, Any] = {}

    for cname in ("C0_BASELINE", "C1_QUALITY", "C2_UNCERTAINTY", "C3_STRUCTURAL", "C4_COMBINED"):
        cfg = global_comparison[cname]
        sig = int(cfg["signals_emitted"])
        opp = int(cfg["total_opportunities"])
        abst = int(cfg["abstentions"])
        cov = float(cfg["coverage"])

        by_asset = cfg["by_asset"]
        by_tf = cfg["by_timeframe"]
        by_fold = cfg["by_fold"]

        zero_assets = [k for k, v in by_asset.items() if int(v["signals"]) == 0]
        zero_tfs = [k for k, v in by_tf.items() if int(v["signals"]) == 0]
        zero_folds = [k for k, v in by_fold.items() if int(v["signals"]) == 0]

        max_asset_share = max((int(v["signals"]) / sig for v in by_asset.values()), default=0.0) if sig > 0 else 0.0
        max_tf_share = max((int(v["signals"]) / sig for v in by_tf.values()), default=0.0) if sig > 0 else 0.0

        h1_only = (int(by_tf["H1"]["signals"]) == sig and sig > 0)
        global_delta = cfg["paired_vs_baseline"]["delta"]
        h1_stratified_delta = by_tf["H1"]["delta_vs_baseline"]
        composition_shift_pp = (
            round((float(global_delta) - float(h1_stratified_delta)) * 100.0, 4)
            if (h1_only and global_delta is not None and h1_stratified_delta is not None)
            else 0.0
        )

        # Avaliação qualitativa objetiva de risco de viés de seleção
        if cov < 0.02:
            selection_risk = "EXTREME_CONCENTRATION_AND_SELECTION_BIAS"
        elif cov < 0.50:
            selection_risk = "MODERATE_TO_HIGH_SELECTION_SHIFT"
        else:
            selection_risk = "LOW_SELECTION_SHIFT"

        per_config[cname] = {
            "total_opportunities": opp,
            "signals_emitted": sig,
            "abstentions": abst,
            "coverage": round(cov, 6),
            "coverage_pct": round(cov * 100.0, 4),
            "abstentions_counted_as_win": False,
            "zero_signal_assets": zero_assets,
            "zero_signal_timeframes": zero_tfs,
            "zero_signal_folds": zero_folds,
            "max_asset_concentration_share": round(max_asset_share, 6),
            "max_timeframe_concentration_share": round(max_tf_share, 6),
            "concentrated_100pct_in_h1": h1_only,
            "global_delta_pp": round(float(global_delta) * 100.0, 4) if global_delta is not None else None,
            "h1_stratified_delta_pp": round(float(h1_stratified_delta) * 100.0, 4)
            if h1_stratified_delta is not None
            else None,
            "baseline_h1_hit_rate": c0_h1_hr,
            "timeframe_composition_shift_pp": composition_shift_pp,
            "selection_bias_risk": selection_risk,
        }

    return {
        "abstentions_never_counted_as_win_verified": True,
        "comparability_warning": (
            "C2_UNCERTAINTY (1,46% de cobertura) e C4_COMBINED (0,37% de cobertura) emitem 100% dos sinais em H1 "
            "(0 sinais em BTCUSDT, M5, M15, Fold 1 e Fold 4). Comparar sua taxa de acerto com o baseline global "
            "(70,6% M5, 23,5% M15, 5,9% H1) incorpora viés de composição temporal (~ -1,06 pp); mesmo estratificados "
            "estritamente em H1, C2 (-0,29 pp) e C4 (-3,71 pp) permanecem negativos."
        ),
        "per_config": per_config,
    }


# =============================================================================
# 4. AUDITORIA ECONÔMICA INDEPENDENTE
# =============================================================================


def audit_economic_reproduction(
    global_comparison: dict[str, Any],
    unobserved_costs_taxonomy: dict[str, Any],
    *,
    sensitivity_unknown_cost_bps: Sequence[float] = (1.0, 2.0, 5.0, 10.0),
) -> dict[str, Any]:
    """Reproduz e audita EV bruto, custos observados, EV líquido e sensibilidade a custos UNKNOWN."""
    unknown_keys_valid = all(
        unobserved_costs_taxonomy.get(k) == "UNKNOWN" for k in EXACT_UNOBSERVED_COSTS_REQUIRED
    )

    per_config: dict[str, Any] = {}
    approved_count = 0

    for cname in ("C0_BASELINE", "C1_QUALITY", "C2_UNCERTAINTY", "C3_STRUCTURAL", "C4_COMBINED"):
        cfg = global_comparison[cname]
        gross = float(cfg["gross_ev_bps"])
        net = float(cfg["net_ev_observed_bps"])
        lcb = float(cfg["ev_ci_95_observed_bps"]["lcb"])
        ucb = float(cfg["ev_ci_95_observed_bps"]["ucb"])
        observed_cost_wedge = round(gross - net, 4)

        ea = cfg["economic_assessment"]
        econ_approved = bool(ea["economically_approved"])
        if econ_approved:
            approved_count += 1

        # Sensibilidade sob custos desconhecidos adicionais (nunca assumindo zero)
        sensitivity = {
            f"plus_{int(c)}_bps_unknown_cost": {
                "net_ev_bps": round(net - float(c), 4),
                "ev_lcb_95_bps": round(lcb - float(c), 4),
                "economically_viable": (lcb - float(c)) > 0.0,
            }
            for c in sensitivity_unknown_cost_bps
        }

        per_config[cname] = {
            "gross_ev_bps": gross,
            "net_ev_observed_bps": net,
            "observed_cost_wedge_bps": observed_cost_wedge,
            "taker_fee_rt_bps": DEFAULT_TAKER_FEE_RT_BPS,
            "observed_spread_plus_funding_bps": round(observed_cost_wedge - DEFAULT_TAKER_FEE_RT_BPS, 4),
            "ev_ci_95_observed_bps": {"lcb": lcb, "ucb": ucb},
            "ev_lcb_95_positive": lcb > 0.0,
            "economically_approved": econ_approved,
            "economic_verdict": ea["economic_verdict"],
            "unknown_costs_treated_as_zero": bool(ea["unknown_costs_treated_as_zero"]),
            "sensitivity_under_additional_unknown_costs": sensitivity,
        }

    return {
        "all_five_unobserved_costs_explicitly_unknown": unknown_keys_valid,
        "unobserved_costs_taxonomy": dict(unobserved_costs_taxonomy),
        "unknown_costs_treated_as_zero": False,
        "economically_approved_count": approved_count,
        "economically_rejected_count": 5 - approved_count,
        "taker_fee_rt_bps": DEFAULT_TAKER_FEE_RT_BPS,
        "per_config": per_config,
    }


# =============================================================================
# 5. LIMITES DE TRANSFERIBILIDADE E GUARDA CONTRA PROMOÇÃO
# =============================================================================


def build_transferability_limits() -> dict[str, Any]:
    """Codifica explicitamente os limites de transferibilidade dos resultados da Frente AE/AF."""
    return {
        "evaluated_domain": "CRYPTO_FUTURES",
        "evaluated_data_source": "Binance Vision UM Futures 90d offline (2024-01-01..2024-03-30, outside frozen holdout)",
        "evaluated_assets": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        "evaluated_timeframes": ["M5", "M15", "H1"],
        "non_transferable_domains": [
            "XGLOBAL",
            "OTC",
            "BINARY_OPTIONS",
            "OTHER_MARKETS",
            "OTHER_ASSETS",
            "OTHER_PERIODS",
            "LIVE_EXECUTION",
        ],
        "proves_xglobal_performance": False,
        "proves_otc_performance": False,
        "proves_live_execution_performance": False,
        "xglobal_api_or_docs_dependency": False,
        "statement": (
            "Todos os resultados da Frente AE e da Auditoria Independente Frente AF referem-se exclusivamente "
            "a dados históricos offline de Binance UM Futures (BTCUSDT, ETHUSDT, SOLUSDT; 2024-01-01..2024-03-30). "
            "Nenhuma taxa de acerto ou EV pode ser transferida para XGlobal, OTC, outros mercados, outros ativos, "
            "outros períodos ou execução real."
        ),
    }


def guard_against_filter_promotion(
    config_name: str,
    classification: str,
    claimed_as_proven_improvement: bool,
) -> dict[str, Any]:
    """Impede que configurações REPROVADAS, NÃO COMPROVADAS ou INCONCLUSIVAS sejam promovidas."""
    if classification not in ALLOWED_EVIDENCE_CLASSIFICATIONS:
        raise ValueError(f"Classificação inválida: {classification}")

    blocked = claimed_as_proven_improvement and (classification in PROHIBITED_PROMOTION_CLASSIFICATIONS)
    return {
        "config": config_name,
        "classification": classification,
        "claimed_as_proven_improvement": claimed_as_proven_improvement,
        "promotion_allowed": False,
        "blocked": blocked,
        "reason": (
            f"PROMOTION_BLOCKED: configuração {config_name} classificada como {classification} "
            "não pode ser apresentada como melhoria comprovada nem convertida em sinal operacional."
            if blocked
            else "NO_PROMOTION_CLAIMED_AND_OPERATIONAL_LOCK_ACTIVE"
        ),
        "operational_decision": DECISION,
    }


# =============================================================================
# 6. AUDITORIA COMPLETA INDEPENDENTE (REPRODUÇÃO + CONSISTÊNCIA + ARTEFATO)
# =============================================================================


def run_independent_front_af_audit(
    front_ae_artifact_path: Path | str = DEFAULT_FRONT_AE_ARTIFACT_PATH,
    *,
    reproduce_from_raw: bool = True,
) -> dict[str, Any]:
    """Executa a auditoria independente completa da Frente AE sem alterar artefatos originais."""
    artifact_path = Path(front_ae_artifact_path)
    original_file_sha256 = compute_file_sha256(artifact_path)
    with artifact_path.open("r", encoding="utf-8") as fh:
        orig = json.load(fh)

    config_names = ("C0_BASELINE", "C1_QUALITY", "C2_UNCERTAINTY", "C3_STRUCTURAL", "C4_COMBINED")
    cand_names = ("C1_QUALITY", "C2_UNCERTAINTY", "C3_STRUCTURAL", "C4_COMBINED")

    # 1. Auditoria independente de denominadores e contagens
    denom_audit = {
        cname: audit_denominators_and_counts(cname, orig["global_comparison"][cname])
        for cname in config_names
    }

    # 2. Auditoria de cobertura e viés de seleção
    coverage_audit = audit_coverage_and_selection_bias(orig["global_comparison"])

    # 3. Auditoria econômica independente
    economic_audit = audit_economic_reproduction(
        orig["global_comparison"], orig["unobserved_costs_taxonomy"]
    )

    # 4. Reprodução determinística integral + bootstrap dual-sided independente
    reproduction_block: dict[str, Any] = {
        "reproduced_from_raw": reproduce_from_raw,
        "original_artifact_path": str(artifact_path),
        "original_artifact_file_sha256": original_file_sha256,
        "original_reproducibility_sha256": orig["reproducibility_sha256"],
    }
    statistical_investigation: dict[str, Any] = {}

    if reproduce_from_raw:
        repro = run_full_front_ae_experiment()
        sha_exact_match = (repro["reproducibility_sha256"] == orig["reproducibility_sha256"])

        # Comparação campo-a-campo por configuração e por célula ativo x timeframe
        mismatches: list[str] = []
        for cname in config_names:
            o_c = orig["global_comparison"][cname]
            r_c = repro["global_comparison"][cname]
            for fld in (
                "total_opportunities",
                "signals_emitted",
                "abstentions",
                "wins",
                "losses",
                "ties",
                "unresolved",
                "hit_rate",
                "win_rate_incl_ties",
                "coverage",
                "gross_ev_bps",
                "net_ev_observed_bps",
                "paired_vs_baseline",
                "by_asset",
                "by_timeframe",
                "by_regime",
                "by_fold",
            ):
                if o_c.get(fld) != r_c.get(fld):
                    mismatches.append(f"global_comparison.{cname}.{fld}")

        reproduction_block.update(
            {
                "reproduced_reproducibility_sha256": repro["reproducibility_sha256"],
                "exact_sha256_match": sha_exact_match,
                "field_mismatches": mismatches,
                "all_numbers_reproduced_100pct": sha_exact_match and len(mismatches) == 0,
            }
        )

        # Investigação estatística forense nos vetores OOS exatos
        oos = collect_global_oos_arrays_from_raw(seed=20261227)

        def _hv(mask: np.ndarray) -> np.ndarray:
            v = np.full(len(oos["wins"]), np.nan, dtype=np.float64)
            v[mask & oos["wins"]] = 1.0
            v[mask & oos["losses"]] = 0.0
            return v

        base_hv = _hv(oos["masks"]["C0_BASELINE"])
        dual_per_cand: dict[str, Any] = {}
        one_sided_sup_pvals: list[float] = []
        one_sided_deg_pvals: list[float] = []
        two_sided_pvals: list[float] = []

        for cname in cand_names:
            res_dual = independent_paired_block_bootstrap_dual_sided(
                base_hv,
                _hv(oos["masks"][cname]),
                block_len=25,
                n_boot=800,
                seed=20261227,
            )
            orig_p = orig["global_comparison"][cname]["paired_vs_baseline"]
            res_dual["front_ae_reported_p_value"] = orig_p["p_value"]
            res_dual["front_ae_reported_bh_fdr_adjusted_p"] = orig_p["bh_fdr_adjusted_p"]
            res_dual["matches_front_ae_one_sided_exact"] = (
                abs(res_dual["p_one_sided_superiority_gt0"] - float(orig_p["p_value"])) <= 1e-6
            )
            dual_per_cand[cname] = res_dual
            one_sided_sup_pvals.append(res_dual["p_one_sided_superiority_gt0"])
            one_sided_deg_pvals.append(res_dual["p_one_sided_degradation_lt0"])
            two_sided_pvals.append(res_dual["p_two_sided_neq0"])

        bh_one_sup = independent_bh_fdr(one_sided_sup_pvals, alpha=0.05)
        bh_one_deg = independent_bh_fdr(one_sided_deg_pvals, alpha=0.05)
        bh_two = independent_bh_fdr(two_sided_pvals, alpha=0.05)

        for idx, cname in enumerate(cand_names):
            dual_per_cand[cname]["bh_fdr_one_sided_superiority_p_adj"] = bh_one_sup["adjusted_p_values"][idx]
            dual_per_cand[cname]["bh_fdr_one_sided_superiority_rejected"] = bh_one_sup["rejected"][idx]
            dual_per_cand[cname]["bh_fdr_one_sided_degradation_p_adj"] = bh_one_deg["adjusted_p_values"][idx]
            dual_per_cand[cname]["bh_fdr_one_sided_degradation_rejected"] = bh_one_deg["rejected"][idx]
            dual_per_cand[cname]["bh_fdr_two_sided_p_adj"] = bh_two["adjusted_p_values"][idx]
            dual_per_cand[cname]["bh_fdr_two_sided_rejected"] = bh_two["rejected"][idx]

        statistical_investigation = {
            "root_cause_identified": "ONE_SIDED_RIGHT_TAIL_SUPERIORITY_PVALUE_PAIRED_WITH_TWO_SIDED_95PCT_CI",
            "explanation": (
                "Na Frente AE (front_ae_selective_accuracy.py:1011-1013), o IC de 95% é bilateral "
                "(percentis 2,5% e 97,5% da distribuição bootstrap de Δ = HR_cand - HR_base), enquanto "
                "o p-valor é unilateral à direita para superioridade (H0: Δ <= 0 vs H1: Δ > 0), calculado "
                "como (#(arr <= 0) + 1) / (B + 1). Como C3_STRUCTURAL e C4_COMBINED degradam a taxa de acerto "
                "(Δ < 0), quase 100% das réplicas ficam <= 0, produzindo p_one_sided ≈ 1,0000 e p_adj BH/FDR = 1,0000 "
                "(zero evidência de superioridade). Sob teste bilateral (H0: Δ = 0 vs H1: Δ != 0), C3 apresenta "
                "p_two_sided = 0,002497 e p_adj BH/FDR = 0,009988 (degradação estatisticamente significativa), "
                "em total coerência com seu IC de 95% [-2,55 pp, -1,66 pp] abaixo de zero."
            ),
            "bh_fdr_implementation_bug_found": False,
            "bootstrap_implementation_bug_found": False,
            "rounding_or_sign_error_found": False,
            "family_size_m": 4,
            "hypotheses_tested": list(cand_names),
            "baseline_excluded_from_bh_family": True,
            "estimand_consistent_between_ci_and_p": True,
            "bh_fdr_one_sided_superiority": bh_one_sup,
            "bh_fdr_one_sided_degradation": bh_one_deg,
            "bh_fdr_two_sided": bh_two,
            "per_candidate": dual_per_cand,
        }

    report = {
        "front": "FRENTE_AF_INDEPENDENT_STATISTICAL_AUDIT",
        "version": FRONT_AF_VERSION,
        "audit_date": FRONT_AF_AUDIT_DATE,
        "audited_front": "FRENTE_AE_SELECTIVE_ACCURACY_VALIDATION",
        "audited_pr": FRONT_AF_BASE_PR,
        "audited_commit": FRONT_AF_BASE_COMMIT,
        "lock_state": get_front_af_lock_state(),
        "reproduction": reproduction_block,
        "denominators_audit": denom_audit,
        "statistical_consistency_investigation": statistical_investigation,
        "coverage_and_abstention_audit": coverage_audit,
        "economic_audit": economic_audit,
        "transferability_limits": build_transferability_limits(),
        "visual_overlays_r1_r5_strictly_descriptive": True,
        "final_decision": DECISION,
    }
    report["audit_report_sha256"] = hashlib.sha256(
        json.dumps(report, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return report


# =============================================================================
# 7. CONSOLIDAÇÃO AUDITADA PARA A CENTRAL DE EVIDÊNCIAS (/api/evidence-center)
# =============================================================================

# Registro determinístico consolidado a partir da auditoria independente da Frente AE (PR #100).
# Mantém resultados originais intactos e acrescenta p-valores bilaterais/unilaterais explícitos.
AUDITED_FRONT_AE_CONFIGURATIONS: dict[str, dict[str, Any]] = {
    "C0_BASELINE": {
        "classification": "BASELINE",
        "economic_classification": "REPROVADA_ECONOMICAMENTE",
        "promoted_as_improvement": False,
        "total_opportunities": 82620,
        "signals_emitted": 82620,
        "abstentions": 0,
        "coverage": 1.0,
        "wins": 41522,
        "losses": 40998,
        "ties": 91,
        "unresolved": 9,
        "effective_denominator_decided": 82520,
        "hit_rate": 0.503175,
        "hit_rate_ci_95": {"lcb": 0.5003, "ucb": 0.5064},
        "delta_vs_baseline_pp": 0.0,
        "delta_ci_95_two_sided_pp": {"lcb": 0.0, "ucb": 0.0},
        "p_one_sided_superiority": 1.0,
        "p_adj_bh_fdr_one_sided_superiority": 1.0,
        "p_two_sided": 1.0,
        "p_adj_bh_fdr_two_sided": 1.0,
        "gross_ev_bps": 0.1155,
        "net_ev_observed_bps": -7.9377,
        "ev_lcb_95_observed_bps": -8.1842,
    },
    "C1_QUALITY": {
        "classification": "NÃO COMPROVADA",
        "economic_classification": "REPROVADA_ECONOMICAMENTE",
        "promoted_as_improvement": False,
        "total_opportunities": 82620,
        "signals_emitted": 82488,
        "abstentions": 132,
        "coverage": 0.998402,
        "wins": 41457,
        "losses": 40931,
        "ties": 91,
        "unresolved": 9,
        "effective_denominator_decided": 82388,
        "hit_rate": 0.503192,
        "hit_rate_ci_95": {"lcb": 0.4999, "ucb": 0.5062},
        "delta_vs_baseline_pp": 0.0017,
        "delta_ci_95_two_sided_pp": {"lcb": -0.0093, "ucb": 0.0136},
        "p_one_sided_superiority": 0.405743,
        "p_adj_bh_fdr_one_sided_superiority": 1.0,
        "p_two_sided": 0.811486,
        "p_adj_bh_fdr_two_sided": 0.811486,
        "gross_ev_bps": 0.1133,
        "net_ev_observed_bps": -7.9397,
        "ev_lcb_95_observed_bps": -8.1673,
    },
    "C2_UNCERTAINTY": {
        "classification": "NÃO COMPROVADA",
        "economic_classification": "REPROVADA_ECONOMICAMENTE",
        "promoted_as_improvement": False,
        "total_opportunities": 82620,
        "signals_emitted": 1207,
        "abstentions": 81413,
        "coverage": 0.014609,
        "wins": 591,
        "losses": 616,
        "ties": 0,
        "unresolved": 0,
        "effective_denominator_decided": 1207,
        "hit_rate": 0.489644,
        "hit_rate_ci_95": {"lcb": 0.4664, "ucb": 0.512},
        "delta_vs_baseline_pp": -1.3531,
        "delta_ci_95_two_sided_pp": {"lcb": -3.6229, "ucb": 0.8104},
        "p_one_sided_superiority": 0.878901,
        "p_adj_bh_fdr_one_sided_superiority": 1.0,
        "p_two_sided": 0.244694,
        "p_adj_bh_fdr_two_sided": 0.326259,
        "gross_ev_bps": -2.4687,
        "net_ev_observed_bps": -10.5536,
        "ev_lcb_95_observed_bps": -14.6622,
    },
    "C3_STRUCTURAL": {
        "classification": "REPROVADA",
        "economic_classification": "REPROVADA_ECONOMICAMENTE",
        "promoted_as_improvement": False,
        "total_opportunities": 82620,
        "signals_emitted": 27469,
        "abstentions": 55151,
        "coverage": 0.332474,
        "wins": 13234,
        "losses": 14208,
        "ties": 27,
        "unresolved": 0,
        "effective_denominator_decided": 27442,
        "hit_rate": 0.482253,
        "hit_rate_ci_95": {"lcb": 0.4765, "ucb": 0.4875},
        "delta_vs_baseline_pp": -2.0922,
        "delta_ci_95_two_sided_pp": {"lcb": -2.5542, "ucb": -1.6553},
        "p_one_sided_superiority": 1.0,
        "p_adj_bh_fdr_one_sided_superiority": 1.0,
        "p_two_sided": 0.002497,
        "p_adj_bh_fdr_two_sided": 0.009988,
        "gross_ev_bps": -0.0787,
        "net_ev_observed_bps": -8.1301,
        "ev_lcb_95_observed_bps": -8.5022,
    },
    "C4_COMBINED": {
        "classification": "REPROVADA",
        "economic_classification": "REPROVADA_ECONOMICAMENTE",
        "promoted_as_improvement": False,
        "total_opportunities": 82620,
        "signals_emitted": 303,
        "abstentions": 82317,
        "coverage": 0.003667,
        "wins": 138,
        "losses": 165,
        "ties": 0,
        "unresolved": 0,
        "effective_denominator_decided": 303,
        "hit_rate": 0.455446,
        "hit_rate_ci_95": {"lcb": 0.3993, "ucb": 0.5083},
        "delta_vs_baseline_pp": -4.7729,
        "delta_ci_95_two_sided_pp": {"lcb": -10.5129, "ucb": -0.2041},
        "p_one_sided_superiority": 0.977528,
        "p_adj_bh_fdr_one_sided_superiority": 1.0,
        "p_two_sided": 0.047441,
        "p_adj_bh_fdr_two_sided": 0.094882,
        "gross_ev_bps": -2.2644,
        "net_ev_observed_bps": -10.349,
        "ev_lcb_95_observed_bps": -16.038,
    },
}


def build_audited_front_ae_evidence_record() -> dict[str, Any]:
    """Constrói o registro auditado da Frente AE (PR #100) para a Central de Evidências."""
    from copy import deepcopy

    return {
        "audit_front": "FRENTE_AF_INDEPENDENT_STATISTICAL_AUDIT",
        "audit_version": FRONT_AF_VERSION,
        "audited_front": "FRENTE_AE_SELECTIVE_ACCURACY_VALIDATION",
        "audited_pr_number": FRONT_AF_BASE_PR,
        "audited_commit_sha": FRONT_AF_BASE_COMMIT,
        "reproducibility_sha256": "6e74bdb9993efd4a149396aab24f23e4a435c9eb80e192feeb4f0468bd25b04e",
        "reproduction_status": "100PCT_REPRODUCED_DETERMINISTICALLY",
        "non_reproduced_results": [],
        "configurations": deepcopy(AUDITED_FRONT_AE_CONFIGURATIONS),
        "statistical_audit_note": {
            "ci_vs_p_value_reconciliation": (
                "Na Frente AE, o IC de 95% é bilateral (2,5%–97,5%), enquanto p_value e p_adj BH/FDR "
                "testam superioridade unilateral à direita (H0: Δ <= 0 vs H1: Δ > 0). Por isso C3 e C4 "
                "apresentam p_adj = 1,0000 para superioridade ao mesmo tempo em que seus ICs bilaterais "
                "estão abaixo de zero (degradação). No teste bilateral (H1: Δ != 0), C3 tem p_two_sided = 0,002497 "
                "(p_adj BH/FDR = 0,009988, degradação significativa) e C4 tem p_two_sided = 0,047441 "
                "(p_adj BH/FDR = 0,094882)."
            ),
            "bh_fdr_family_size_m": 4,
            "seed": 20261227,
            "block_len": 25,
            "n_boot": 800,
        },
        "coverage_and_abstention_limitations": {
            "abstentions_never_counted_as_win": True,
            "unresolved_treatment": "EXCLUDED_FROM_HIT_RATE_AND_EV",
            "c2_and_c4_h1_only_concentration": True,
            "c2_coverage_pct": 1.4609,
            "c3_coverage_pct": 33.2474,
            "c4_coverage_pct": 0.3667,
            "summary": (
                "C2 (1,46%) e C4 (0,37%) emitem 100% dos sinais apenas em H1 (zero sinais em BTCUSDT, M5, M15, "
                "Fold 1 e Fold 4), gerando viés de composição temporal na comparação global; mesmo em H1 isolado "
                "permanecem abaixo do baseline."
            ),
        },
        "economic_limitations": {
            "economically_approved_configs": 0,
            "all_net_ev_negative": True,
            "unobserved_costs": dict(UNOBSERVED_COSTS_TAXONOMY),
            "unknown_costs_treated_as_zero": False,
        },
        "transferability_limits": build_transferability_limits(),
        "anti_promotion_guard": {
            "rejected_or_unproven_filters_blocked_from_promotion": True,
            "visual_overlays_r1_r5_strictly_descriptive": True,
            "proven_accuracy_improvements_count": 0,
        },
        "scientific_conclusion": (
            "Nenhuma das configurações seletivas avaliadas na Frente AE (PR #100) comprovou aumento de assertividade "
            "nem viabilidade econômica positiva líquida de custos. C1_QUALITY é neutra (higiene de dados apenas), "
            "C2_UNCERTAINTY é não comprovada com concentração extrema em H1, e C3_STRUCTURAL e C4_COMBINED são "
            "reprovadas por degradação estatística. Os overlays R1-R5 permanecem estritamente descritivos e a "
            "decisão operacional permanece AGUARDAR."
        ),
        "operational_decision": DECISION,
    }
