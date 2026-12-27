"""Frente AG — Congelamento Científico, Consolidação das Evidências e Preparação para Revisão Humana.

Formaliza o encerramento do ciclo atual de pesquisa preditiva do TITAN VISION AI até a
Frente AF (PR #101, commit 23b495e978d8abd6916ff26ddef335e3e59629e8), estabelece a
Política Explícita de Não Promoção, consolida a Matriz Única de Prontidão (7 estados
sem promoção automática), registra o inventário verificável das PRs abertas com plano
sugerido de revisão humana e documenta o diagnóstico de disponibilidade web/produção
separando fatos verificados de pendências.

PROIBIÇÕES PERMANENTES:
- Nenhuma nova estratégia preditiva, indicador, filtro ou motor de decisão.
- Nenhuma alteração na produção, Render, Neon, main, PasswordGate ou overlays R1–R5.
- Nenhuma conexão com XGlobal ou corretora, nenhuma coleta ao vivo, nenhuma ordem real.
- Holdout congelado e intocado (apenas verificação de hash SHA-256).

VEREDITO OBRIGATÓRIO: DECISION = "AGUARDAR".
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

FRONT_AG_VERSION = "1.0.0-front-ag"
FRONT_AG_BRANCH = "dev/front-ag-scientific-freeze-consolidation-2026-12-27"
FRONT_AG_BASE_BRANCH = "dev/front-af-independent-statistical-audit-2026-12-27"
FRONT_AG_BASE_COMMIT = "23b495e978d8abd6916ff26ddef335e3e59629e8"
FRONT_AG_BASE_PR = 101
FRONT_AG_AUDIT_DATE = "2026-12-27"
ORIGIN_MAIN_SHA_AT_AUDIT = "a2540ccfb1d81095f639d134014fc9cbfbaea036"

FRONT_AG_PERMANENT_LOCKS: dict[str, Any] = {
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

UNIFIED_READINESS_STATE_ORDER: tuple[str, ...] = (
    "CODE_TESTED",
    "DATA_VALIDATED",
    "CAUSALITY_VALIDATED",
    "STATISTICALLY_SUPPORTED",
    "ECONOMICALLY_SUPPORTED",
    "EXECUTION_COSTS_KNOWN",
    "OPERATIONALLY_AUTHORIZED",
)

# =============================================================================
# SEÇÃO 3 — CONGELAMENTO FORMAL DO CICLO DE PESQUISA PREDITIVA (C0–C4)
# =============================================================================

CONSOLIDATED_CONFIG_CLASSIFICATIONS: dict[str, dict[str, Any]] = {
    "C0_BASELINE": {
        "classification": "BASELINE",
        "coverage_pct": 100.0,
        "decided_signals": 82520,
        "hit_rate_pct": 50.3175,
        "delta_pp_vs_baseline": 0.0,
        "ev_net_bps": -7.9438,
        "ev_net_lcb95_bps": -8.2889,
        "economically_approved": False,
        "predictive_promotion_allowed": False,
        "audit_reference": "PR #100 (1198ca43) / PR #101 (23b495e9)",
    },
    "C1_QUALITY": {
        "classification": "NÃO COMPROVADA",
        "coverage_pct": 99.839,
        "decided_signals": 82388,
        "hit_rate_pct": 50.3192,
        "delta_pp_vs_baseline": 0.0017,
        "ci95_delta_pp": [-0.0093, 0.0136],
        "p_one_sided_superiority": 0.405743,
        "p_adj_bh_one_sided": 1.0,
        "p_two_sided": 0.811486,
        "p_adj_bh_two_sided": 0.811486,
        "ev_net_bps": -7.9438,
        "ev_net_lcb95_bps": -8.2932,
        "economically_approved": False,
        "predictive_promotion_allowed": False,
        "audit_reference": "PR #100 (1198ca43) / PR #101 (23b495e9)",
    },
    "C2_UNCERTAINTY": {
        "classification": "NÃO COMPROVADA",
        "coverage_pct": 1.4609,
        "decided_signals": 1207,
        "hit_rate_pct": 48.9644,
        "delta_pp_vs_baseline": -1.3531,
        "ci95_delta_pp": [-3.6229, 0.8104],
        "p_one_sided_superiority": 0.878901,
        "p_adj_bh_one_sided": 1.0,
        "p_two_sided": 0.244694,
        "p_adj_bh_two_sided": 0.326259,
        "ev_net_bps": -8.5906,
        "ev_net_lcb95_bps": -11.3358,
        "economically_approved": False,
        "predictive_promotion_allowed": False,
        "coverage_warning": "100% dos sinais concentrados em H1; 0 sinais em BTCUSDT, M5, M15, Fold 1 e Fold 4.",
        "audit_reference": "PR #100 (1198ca43) / PR #101 (23b495e9)",
    },
    "C3_STRUCTURAL": {
        "classification": "REPROVADA",
        "coverage_pct": 33.2474,
        "decided_signals": 27442,
        "hit_rate_pct": 48.2253,
        "delta_pp_vs_baseline": -2.0922,
        "ci95_delta_pp": [-2.5542, -1.6553],
        "p_one_sided_superiority": 1.0,
        "p_adj_bh_one_sided": 1.0,
        "p_two_sided": 0.002497,
        "p_adj_bh_two_sided": 0.009988,
        "ev_net_bps": -8.8147,
        "ev_net_lcb95_bps": -9.3183,
        "economically_approved": False,
        "predictive_promotion_allowed": False,
        "audit_reference": "PR #100 (1198ca43) / PR #101 (23b495e9)",
    },
    "C4_COMBINED": {
        "classification": "REPROVADA",
        "coverage_pct": 0.3667,
        "decided_signals": 303,
        "hit_rate_pct": 45.5446,
        "delta_pp_vs_baseline": -4.7729,
        "ci95_delta_pp": [-10.5129, -0.2041],
        "p_one_sided_superiority": 0.977528,
        "p_adj_bh_one_sided": 1.0,
        "p_two_sided": 0.047441,
        "p_adj_bh_two_sided": 0.094882,
        "ev_net_bps": -10.3519,
        "ev_net_lcb95_bps": -16.0389,
        "economically_approved": False,
        "predictive_promotion_allowed": False,
        "coverage_warning": "100% dos sinais concentrados em H1; 0 sinais em BTCUSDT, M5, M15, Fold 1 e Fold 4.",
        "audit_reference": "PR #100 (1198ca43) / PR #101 (23b495e9)",
    },
}

NON_PROMOTION_POLICY: dict[str, Any] = {
    "policy_id": "TITAN-NON-PROMOTION-POLICY-V1",
    "effective_date": FRONT_AG_AUDIT_DATE,
    "statement": (
        "Nenhum filtro, indicador, configuração ou resultado experimental poderá ser "
        "apresentado como melhoria comprovada de assertividade sem nova evidência "
        "independente, prospectiva, estatisticamente válida e economicamente positiva."
    ),
    "required_criteria": [
        "independent_replication",
        "prospective_out_of_sample",
        "statistically_valid_after_multiple_testing",
        "economically_positive_net_ev_lcb95",
        "execution_costs_measured_not_unknown",
        "same_target_market_domain",
        "explicit_human_approval",
    ],
    "preserves_negative_results": True,
    "deletes_historical_experiments": False,
    "overlays_r1_to_r5_strictly_descriptive": True,
}

PREDICTIVE_RESEARCH_FREEZE_RECORD: dict[str, Any] = {
    "cycle_id": "TITAN-PREDICTIVE-CYCLE-B-TO-AF",
    "cycle_status": "FROZEN_FORMALLY_CLOSED",
    "freeze_date": FRONT_AG_AUDIT_DATE,
    "authoritative_base_pr": FRONT_AG_BASE_PR,
    "authoritative_base_commit": FRONT_AG_BASE_COMMIT,
    "reproducibility_sha256": "6e74bdb9993efd4a149396aab24f23e4a435c9eb80e192feeb4f0468bd25b04e",
    "configurations": CONSOLIDATED_CONFIG_CLASSIFICATIONS,
    "economically_approved_count": 0,
    "total_configurations_audited": 5,
    "all_net_ev_negative": True,
    "predictive_influence_authorized": False,
    "source_domain": "BINANCE_UM_FUTURES_OFFLINE_90D",
    "non_transferable_domains": [
        "OTC",
        "XGLOBAL",
        "BINARY_OPTIONS",
        "CRYPTO_SPOT",
        "FX_SPOT",
        "OTHER_MARKETS_ASSETS_PERIODS",
        "LIVE_EXECUTION",
    ],
    "unknown_execution_costs": {
        "slippage_bps": "UNKNOWN",
        "sub_bar_latency_ms": "UNKNOWN",
        "market_impact_bps": "UNKNOWN",
        "orderbook_depth_l2_plus": "UNKNOWN",
        "real_execution_fills": "UNKNOWN",
    },
    "non_promotion_policy": NON_PROMOTION_POLICY,
    "operational_decision": "AGUARDAR",
}


def evaluate_promotion_request(
    candidate_name: str,
    *,
    independent_replication: bool = False,
    prospective_out_of_sample: bool = False,
    statistically_valid_after_multiple_testing: bool = False,
    economically_positive_net_ev_lcb95: bool = False,
    execution_costs_measured_not_unknown: bool = False,
    same_target_market_domain: bool = False,
    explicit_human_approval: bool = False,
) -> dict[str, Any]:
    """Aplica programaticamente a Política Explícita de Não Promoção da Frente AG.

    Bloqueia qualquer tentativa de promover filtros, indicadores, configurações ou
    resultados experimentais sem todos os critérios prospectivos obrigatórios e enquanto
    as travas permanentes do contrato operacional mantiverem DECISION = AGUARDAR.
    """
    checks = {
        "independent_replication": bool(independent_replication),
        "prospective_out_of_sample": bool(prospective_out_of_sample),
        "statistically_valid_after_multiple_testing": bool(statistically_valid_after_multiple_testing),
        "economically_positive_net_ev_lcb95": bool(economically_positive_net_ev_lcb95),
        "execution_costs_measured_not_unknown": bool(execution_costs_measured_not_unknown),
        "same_target_market_domain": bool(same_target_market_domain),
        "explicit_human_approval": bool(explicit_human_approval),
    }
    blocking_reasons = [f"MISSING_CRITERION:{k}" for k, passed in checks.items() if not passed]

    if candidate_name in CONSOLIDATED_CONFIG_CLASSIFICATIONS:
        cls = CONSOLIDATED_CONFIG_CLASSIFICATIONS[candidate_name]["classification"]
        blocking_reasons.append(f"FROZEN_CYCLE_CLASSIFICATION:{candidate_name}={cls}")

    if not FRONT_AG_PERMANENT_LOCKS["predictive_influence_authorized"]:
        blocking_reasons.append("PERMANENT_LOCK:predictive_influence_authorized=False")
    if not FRONT_AG_PERMANENT_LOCKS["can_change_decision_from_aguardar"]:
        blocking_reasons.append("PERMANENT_LOCK:can_change_decision_from_aguardar=False")

    return {
        "candidate_name": candidate_name,
        "promotion_approved": False,
        "auto_promotion_allowed": False,
        "criteria_checked": checks,
        "blocking_reasons": blocking_reasons,
        "operational_decision": "AGUARDAR",
    }


# =============================================================================
# SEÇÃO 5 — MATRIZ ÚNICA DE PRONTIDÃO (7 ESTADOS OBRIGATÓRIOS)
# =============================================================================

UNIFIED_READINESS_MATRIX: dict[str, dict[str, Any]] = {
    "CODE_TESTED": {
        "current_status": "SATISFIED",
        "supporting_evidence": (
            "Suíte Python completa (1269+ testes aprovados, 0 falhas), node --check, "
            "10/10 suítes JS e Chrome real nos 3 viewports (1440x900, 390x844, 360x740), "
            "checkout limpo e CI remoto GitHub Actions (push + pull_request) verdes na PR #101."
        ),
        "pending_requirement": (
            "Revisão humana formal e decisão de integração gradual da cadeia de PRs "
            "em branch isolada para main (nenhuma PR da cadeia #45–#101 foi mesclada em main)."
        ),
        "responsible_authorizer": "Revisor humano / proprietário do repositório (davicruel2003-dev)",
        "auto_promotes_next": False,
    },
    "DATA_VALIDATED": {
        "current_status": "PARTIALLY_SATISFIED",
        "supporting_evidence": (
            "270/270 ativo-dias Q1 2024 Binance Vision UM Futures (BTCUSDT, ETHUSDT, SOLUSDT) "
            "com checksums verificados, 388.350 barras L1 OBSERVED e 450 STALE (0,12%), "
            "reprodução 100% determinística na Frente AE/AF (SHA-256 6e74bdb9...)."
        ),
        "pending_requirement": (
            "Dados fora de Q1 2024 (períodos adicionais), dados do domínio alvo caso se "
            "pretenda extrapolar para fora de Binance UM Futures, profundidade L2+ e "
            "fills reais de execução (mantendo o holdout congelado até pré-registro formal)."
        ),
        "responsible_authorizer": "Pesquisa científica + aprovação humana antes de qualquer coleta nova",
        "auto_promotes_next": False,
    },
    "CAUSALITY_VALIDATED": {
        "current_status": "SATISFIED",
        "supporting_evidence": (
            "Testes de perturbação futura com MAX_ABS_DIFF = 0.0 nos 3 ativos, "
            "zero carry-forward em barras STALE, exclusão correta de 9 observações unresolved "
            "e invariante confirmada de que abstenções nunca são contabilizadas como WIN (PR #96–#101)."
        ),
        "pending_requirement": (
            "Revalidação causal obrigatória caso qualquer novo pipeline, feature ou fonte "
            "de dados seja introduzido em um futuro ciclo de pesquisa autorizado."
        ),
        "responsible_authorizer": "Auditoria técnica independente + revisão humana",
        "auto_promotes_next": False,
    },
    "STATISTICALLY_SUPPORTED": {
        "current_status": "NOT_SATISFIED",
        "supporting_evidence": (
            "0/24 hipóteses aprovadas na Frente Y/Z (BH/FDR q=1,0; 0/120 folds positivos) e "
            "0/4 filtros superiores ao baseline na Frente AE/AF: C1 (+0,0017 pp, p_two=0,8115) e "
            "C2 (-1,3531 pp, p_two=0,2447, 100% em H1) = NÃO COMPROVADA; C3 (-2,0922 pp, "
            "p_adj_two=0,009988) e C4 (-4,7729 pp, p_two=0,047441, 100% em H1) = REPROVADA."
        ),
        "pending_requirement": (
            "Nova evidência independente, prospectiva e pré-registrada com melhora estatisticamente "
            "significativa após correção de múltiplas hipóteses (BH/FDR), sem viés de concentração "
            "por timeframe/ativo e sem ajuste retrospectivo de thresholds."
        ),
        "responsible_authorizer": "Auditoria estatística independente + aprovação humana",
        "auto_promotes_next": False,
    },
    "ECONOMICALLY_SUPPORTED": {
        "current_status": "NOT_SATISFIED",
        "supporting_evidence": (
            "0/5 configurações economicamente aprovadas na Frente AE/AF (EV líquido negativo "
            "em todas: C0 -7,94 bps, C1 -7,94 bps, C2 -8,59 bps, C3 -8,81 bps, C4 -10,35 bps; "
            "0/5 com EV_LCB_95 > 0) e 24/24 hipóteses negativas na Frente Z (custo adicional "
            "máximo suportável = 0,0 bps)."
        ),
        "pending_requirement": (
            "Demonstração reproduzível de EV_LCB_95 > 0 líquido após todos os custos observados "
            "e estresse realista de custos incertos, consistente entre folds, ativos e regimes."
        ),
        "responsible_authorizer": "Auditoria econômica independente + aprovação humana",
        "auto_promotes_next": False,
    },
    "EXECUTION_COSTS_KNOWN": {
        "current_status": "NOT_SATISFIED",
        "supporting_evidence": (
            "Apenas piso observável medido em Binance UM Futures (taxa taker 8,00 bps RT + "
            "spread L1 médio 0,02–0,11 bps + funding proporcional). Permanecem explicitamente "
            "UNKNOWN: slippage_bps, sub_bar_latency_ms, market_impact_bps, orderbook_depth_l2_plus "
            "e real_execution_fills (nunca convertidos em zero)."
        ),
        "pending_requirement": (
            "Medição empírica auditável de slippage, latência sub-barra, impacto de mercado, "
            "profundidade L2+ e fills reais no mercado-alvo antes de qualquer inferência econômica real."
        ),
        "responsible_authorizer": "Auditoria de microestrutura/execução + aprovação humana",
        "auto_promotes_next": False,
    },
    "OPERATIONALLY_AUTHORIZED": {
        "current_status": "BLOCKED",
        "supporting_evidence": (
            "Bloqueado pelas 12 travas permanentes (REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, "
            "predictive_influence_authorized=False, can_change_decision_from_aguardar=False) "
            "e pela reprovação dos critérios estatísticos, econômicos e de custos de execução. "
            "DECISION = AGUARDAR."
        ),
        "pending_requirement": (
            "Satisfação comprovada e independente de todos os 6 estados anteriores, revisão "
            "humana formal, auditoria de segurança operacional e autorização explícita do "
            "proprietário do projeto."
        ),
        "responsible_authorizer": "Proprietário do projeto / decisão humana explícita (nunca automático)",
        "auto_promotes_next": False,
    },
}


def attempt_unified_matrix_promotion(
    target_state: str,
    *,
    explicit_human_approval: bool = False,
) -> dict[str, Any]:
    """Garante ausência total de promoção automática na Matriz Única de Prontidão."""
    if target_state not in UNIFIED_READINESS_MATRIX:
        raise ValueError(f"Estado desconhecido na matriz de prontidão: {target_state}")

    blocking_reasons: list[str] = []
    if not explicit_human_approval:
        blocking_reasons.append("AUTOMATIC_PROMOTION_PROHIBITED: aprovação humana explícita ausente.")

    entry = UNIFIED_READINESS_MATRIX[target_state]
    if target_state == "OPERATIONALLY_AUTHORIZED":
        for prereq in UNIFIED_READINESS_STATE_ORDER:
            if prereq == "OPERATIONALLY_AUTHORIZED":
                continue
            st = UNIFIED_READINESS_MATRIX[prereq]["current_status"]
            if st != "SATISFIED":
                blocking_reasons.append(f"PREREQUISITE_NOT_SATISFIED:{prereq}={st}")
        if not FRONT_AG_PERMANENT_LOCKS["can_change_decision_from_aguardar"]:
            blocking_reasons.append("PERMANENT_LOCK:can_change_decision_from_aguardar=False")
    elif entry["current_status"] != "SATISFIED":
        blocking_reasons.append(f"DIRECT_EVIDENCE_NOT_SATISFIED:{target_state}={entry['current_status']}")

    return {
        "target_state": target_state,
        "current_status": entry["current_status"],
        "promoted": False,
        "auto_promotion_allowed": False,
        "explicit_human_approval": bool(explicit_human_approval),
        "blocking_reasons": blocking_reasons,
        "operational_decision": "AGUARDAR",
    }


# =============================================================================
# SEÇÃO 6 — INVENTÁRIO VERIFICÁVEL DAS PRs E PLANO DE REVISÃO HUMANA
# =============================================================================

CORE_REFERENCE_PRS: list[dict[str, Any]] = [
    {
        "pr_number": 98,
        "front": "Frente AA",
        "title": "Frente AA — Consolidação Final de Evidências, Governança Preditiva e Prontidão Web (DECISION = AGUARDAR)",
        "head_branch": "dev/front-aa-final-evidence-governance-web-readiness-2026-12-27",
        "base_branch": "dev/front-z-economic-robustness-uncertain-costs-2026-12-27",
        "head_commit": "5fcc82e041c17f7b9c73dd8c5abf6d1c75490ee7",
        "state": "OPEN",
        "draft_state": "DRAFT",
        "ci_status": "SUCCESS",
        "mergeable": "MERGEABLE",
        "merged_to_main": False,
        "depends_on_pr": 97,
        "shared_files_in_98_to_101": [
            ".github/workflows/validacao-integrada.yml",
            "backend/app/front_aa_evidence_governance.py",
        ],
        "integration_risk": "BAIXO_NO_ENCADEAMENTO (base da Central de Evidências; compartilhada com #101)",
        "documentary_recommendation": "revisar e integrar futuramente em ordem encadeada após autorização humana",
    },
    {
        "pr_number": 99,
        "front": "Frente AC",
        "title": "Frente AC — Otimização de Consumo, Keep-Alive Opcional e Proteção da Cota Gratuita (DECISION = AGUARDAR)",
        "head_branch": "dev/front-ac-render-free-quota-protection-2026-12-27",
        "base_branch": "dev/front-aa-final-evidence-governance-web-readiness-2026-12-27",
        "head_commit": "d54dd0fc86c13ec47acda876f3c320eec722afb5",
        "state": "OPEN",
        "draft_state": "DRAFT",
        "ci_status": "SUCCESS",
        "mergeable": "MERGEABLE",
        "merged_to_main": False,
        "depends_on_pr": 98,
        "shared_files_in_98_to_101": [
            ".github/workflows/validacao-integrada.yml",
        ],
        "integration_risk": "BAIXO_NO_ENCADEAMENTO (depende diretamente da PR #98; altera backend/app/service.py)",
        "documentary_recommendation": "revisar e integrar futuramente em ordem encadeada após autorização humana",
    },
    {
        "pr_number": 100,
        "front": "Frente AE",
        "title": "[DRAFT] Frente AE — Precisão Seletiva e Validação Estatística de Filtros (DECISION = AGUARDAR)",
        "head_branch": "dev/front-ae-selective-accuracy-validation-2026-12-27",
        "base_branch": "dev/front-ac-render-free-quota-protection-2026-12-27",
        "head_commit": "1198ca434818b3c9868e4b2f100d09751d8e4515",
        "state": "OPEN",
        "draft_state": "DRAFT",
        "ci_status": "SUCCESS",
        "mergeable": "MERGEABLE",
        "merged_to_main": False,
        "depends_on_pr": 99,
        "shared_files_in_98_to_101": [
            ".github/workflows/validacao-integrada.yml",
        ],
        "integration_risk": "BAIXO_NO_ENCADEAMENTO (depende diretamente da PR #99; preserva resultados negativos C0–C4)",
        "documentary_recommendation": "revisar e integrar futuramente em ordem encadeada após autorização humana",
    },
    {
        "pr_number": 101,
        "front": "Frente AF",
        "title": "Frente AF — Auditoria Estatística Independente e Consolidação das Evidências Preditivas (DRAFT)",
        "head_branch": "dev/front-af-independent-statistical-audit-2026-12-27",
        "base_branch": "dev/front-ae-selective-accuracy-validation-2026-12-27",
        "head_commit": "23b495e978d8abd6916ff26ddef335e3e59629e8",
        "state": "OPEN",
        "draft_state": "DRAFT",
        "ci_status": "SUCCESS",
        "mergeable": "MERGEABLE",
        "merged_to_main": False,
        "depends_on_pr": 100,
        "shared_files_in_98_to_101": [
            ".github/workflows/validacao-integrada.yml",
            "backend/app/front_aa_evidence_governance.py",
        ],
        "integration_risk": "BAIXO_NO_ENCADEAMENTO (depende diretamente da PR #100; merge-tree limpo contra origin/main)",
        "documentary_recommendation": "revisar e integrar futuramente em ordem encadeada após autorização humana",
    },
]

PR_CONSOLIDATION_INVENTORY: dict[str, Any] = {
    "repository": "davicruel2003-dev/Titan",
    "verified_on": FRONT_AG_AUDIT_DATE,
    "origin_main_sha": ORIGIN_MAIN_SHA_AT_AUDIT,
    "total_open_prs_before_front_ag": 82,
    "main_linear_chain_45_to_101_count": 55,
    "out_of_chain_open_prs_count": 27,
    "merge_tree_pr101_vs_origin_main_clean": True,
    "merge_tree_pr101_vs_origin_main_sha": "e244a299274a4d91d5c238c9a0d267a23e2c3b66",
    "assumed_merged_to_main": False,
    "actions_executed": [],
    "core_reference_chain_98_to_101": CORE_REFERENCE_PRS,
    "out_of_chain_summary": {
        "legacy_conflicting_with_main": [3, 4, 6, 7, 9, 11, 16, 26],
        "legacy_audit_subchain_depending_on_26": [27, 28, 29, 30, 31, 32, 33],
        "early_standalone_mergeable": [8, 12],
        "pre_chain_standalone_or_subchain": [37, 38, 39, 41, 42, 43, 44],
        "standalone_ci_failure": [40],
        "side_branches_off_main_chain": [47, 64],
    },
    "full_inventory_artifact_outside_git": "/workspace/gb132-front-ag-audit/pr_inventory.json",
    "suggested_human_review_plan": [
        {
            "phase": 1,
            "scope": "Triagem e arquivamento humano de PRs obsoletas ou com conflito/CI quebrado",
            "prs": [3, 4, 6, 7, 9, 11, 16, 26, 27, 28, 29, 30, 31, 32, 33, 40, 47, 64],
            "action_requires_human": True,
            "executed": False,
        },
        {
            "phase": 2,
            "scope": "Revisão humana de PRs isoladas anteriores à cadeia (#8, #12, #37–#39, #41–#44) para verificar sobreposição com #45–#101",
            "prs": [8, 12, 37, 38, 39, 41, 42, 43, 44],
            "action_requires_human": True,
            "executed": False,
        },
        {
            "phase": 3,
            "scope": "Revisão humana da cadeia linear consolidada (#45 -> ... -> #97) verificando contratos de segurança, UI descritiva e testes",
            "prs_range": "#45..#97 (exceto #47 e #64)",
            "action_requires_human": True,
            "executed": False,
        },
        {
            "phase": 4,
            "scope": "Revisão humana em ordem estrita do bloco final de governança e auditoria (#98 -> #99 -> #100 -> #101 -> PR da Frente AG)",
            "prs": [98, 99, 100, 101],
            "action_requires_human": True,
            "executed": False,
        },
        {
            "phase": 5,
            "scope": "Decisão humana explícita sobre eventual integração à main e janela de publicação (mantendo DECISION = AGUARDAR)",
            "prs": [],
            "action_requires_human": True,
            "executed": False,
        },
    ],
}

# =============================================================================
# SEÇÃO 7 — DIAGNÓSTICO DE DISPONIBILIDADE WEB E SEPARAÇÃO DE PRODUÇÃO
# =============================================================================

WEB_AVAILABILITY_DIAGNOSIS: dict[str, Any] = {
    "production_interventions_executed": [],
    "render_modified": False,
    "neon_modified": False,
    "github_pages_modified": False,
    "dns_or_billing_modified": False,
    "keep_alive_enabled": False,
    "availability_invented": False,
    "verified_facts": {
        "public_app_url": "https://titan-vision-ai.onrender.com",
        "last_verified_http_status": 503,
        "last_verified_timestamp_brt": "2026-12-27 13:12 BRT",
        "known_quota_or_billing_limitation": (
            "Render Free workspace atingiu o limite mensal gratuito de 750h/mês "
            "(evento evt-dcog268ae00c739arsvg — Monthly Quota Exceeded), compartilhado "
            "entre 4 serviços Free do workspace (incluindo titan-vision-ai e aviator-api*)."
        ),
        "published_main_branch_sha": ORIGIN_MAIN_SHA_AT_AUDIT,
        "tested_branch_head_sha_front_af": FRONT_AG_BASE_COMMIT,
        "branch_vs_production_gap": (
            "Todo o código das Frentes B até AG (cadeia de PRs #45–#101 + Frente AG) "
            "existe apenas em branches isoladas de desenvolvimento (DRAFT) e NÃO está "
            "mesclado em main nem publicado em produção."
        ),
    },
    "pending_verifications": {
        "front_ad_scheduled_check": (
            "Verificação programada da Frente AD agendada para 2026-12-31 21:05 BRT "
            "(logo após o reset mensal da cota gratuita do Render em 2027-01-01 00:00 UTC) "
            "para confirmar se https://titan-vision-ai.onrender.com retoma HTTP 200 sem intervenção paga."
        ),
        "other_workspace_services_human_decision": (
            "Eventual suspensão/gestão de outros serviços Free do workspace (como aviator-api*) "
            "depende exclusivamente de decisão humana fora do escopo desta frente."
        ),
    },
}


def build_front_ag_evidence_record() -> dict[str, Any]:
    """Retorna o payload auditado da Frente AG para integração à Central de Evidências."""
    return {
        "front_id": "AG",
        "version": FRONT_AG_VERSION,
        "branch": FRONT_AG_BRANCH,
        "base_branch": FRONT_AG_BASE_BRANCH,
        "base_pr_number": FRONT_AG_BASE_PR,
        "base_commit_sha": FRONT_AG_BASE_COMMIT,
        "audit_date": FRONT_AG_AUDIT_DATE,
        "permanent_locks": deepcopy(FRONT_AG_PERMANENT_LOCKS),
        "predictive_research_freeze": deepcopy(PREDICTIVE_RESEARCH_FREEZE_RECORD),
        "unified_readiness_matrix": {
            "state_order": list(UNIFIED_READINESS_STATE_ORDER),
            "auto_promotion_allowed": False,
            "operational_decision": "AGUARDAR",
            "states": deepcopy(UNIFIED_READINESS_MATRIX),
        },
        "pr_consolidation_inventory": deepcopy(PR_CONSOLIDATION_INVENTORY),
        "web_availability_diagnosis": deepcopy(WEB_AVAILABILITY_DIAGNOSIS),
        "overlays_r1_to_r5_strictly_descriptive": True,
        "password_gate_unchanged": True,
        "operational_decision": "AGUARDAR",
    }
