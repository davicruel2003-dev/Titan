"""Testes obrigatórios da Frente AF — Auditoria Estatística Independente e Consolidação na Central de Evidências.

Cobertura obrigatória (Seção 9):
- Testes unitários da auditoria.
- Testes matemáticos independentes.
- Testes de pareamento.
- Testes de bootstrap (unilateral vs bilateral e coerência com IC 95%).
- Testes de correção BH/FDR (step-up exato).
- Testes de cobertura, concentração e viés de seleção (abstenção nunca = WIN).
- Testes de denominadores (WIN+LOSS vs WIN+LOSS+TIE vs sinais; tratamento de unresolved).
- Testes econômicos (EV bruto, EV líquido, custos UNKNOWN nunca = 0, sensibilidade).
- Reexecução determinística (quando o artefato offline local existe, sem alterá-lo).
- Integração ASGI com Central de Evidências (/api/evidence-center) e preservação das 12 travas.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.front_aa_evidence_governance import build_evidence_center_payload, verify_protected_files_integrity
from app.front_ae_selective_accuracy import UNOBSERVED_COSTS_TAXONOMY
from app.front_af_independent_audit import (
    ALLOWED_EVIDENCE_CLASSIFICATIONS,
    AUDITED_FRONT_AE_CONFIGURATIONS,
    DECISION,
    DEFAULT_FRONT_AE_ARTIFACT_PATH,
    FRONT_AF_BASE_COMMIT,
    FRONT_AF_BASE_PR,
    audit_coverage_and_selection_bias,
    audit_denominators_and_counts,
    audit_economic_reproduction,
    build_audited_front_ae_evidence_record,
    build_transferability_limits,
    compute_file_sha256,
    get_front_af_lock_state,
    guard_against_filter_promotion,
    independent_bh_fdr,
    independent_paired_block_bootstrap_dual_sided,
    run_independent_front_af_audit,
)
from app.main import build_app
from app.store import Store


def test_denominators_and_counts_all_five_configs():
    """Verifica identidades exatas de denominadores, WIN/LOSS/TIE/unresolved e abstenções."""
    for cname, cfg in AUDITED_FRONT_AE_CONFIGURATIONS.items():
        # Adapta para o formato de entrada de audit_denominators_and_counts
        sample = {
            "total_opportunities": cfg["total_opportunities"],
            "signals_emitted": cfg["signals_emitted"],
            "abstentions": cfg["abstentions"],
            "wins": cfg["wins"],
            "losses": cfg["losses"],
            "ties": cfg["ties"],
            "unresolved": cfg["unresolved"],
            "coverage": cfg["coverage"],
            "hit_rate": cfg["hit_rate"],
            "win_rate_incl_ties": round(cfg["wins"] / (cfg["wins"] + cfg["losses"] + cfg["ties"]), 6),
        }
        res = audit_denominators_and_counts(cname, sample)
        assert res["all_checks_passed"] is True, f"{cname}: {res['checks']}"
        assert res["effective_denominator_decided"] == cfg["effective_denominator_decided"]
        assert res["checks"]["abstentions_never_counted_as_win"] is True
        assert res["checks"]["unresolved_excluded_from_hit_rate"] is True


def test_denominators_detects_broken_accounting_or_abstention_as_win():
    """Garante que qualquer inflação de WIN por abstenção ou divergência de denominador falha na auditoria."""
    bad = {
        "total_opportunities": 100,
        "signals_emitted": 40,
        "abstentions": 60,
        "wins": 50,  # impossível: wins > signals_emitted
        "losses": 10,
        "ties": 0,
        "unresolved": 0,
        "coverage": 0.40,
        "hit_rate": 0.50,
        "win_rate_incl_ties": 0.50,
    }
    res = audit_denominators_and_counts("BAD_CFG", bad)
    assert res["all_checks_passed"] is False
    assert res["checks"]["signals_eq_win_loss_tie_unresolved"] is False
    assert res["checks"]["abstentions_never_counted_as_win"] is False


def test_independent_bh_fdr_exact_step_up_formula():
    """Valida independentemente a fórmula step-up de Benjamini-Hochberg nos vetores unilateral e bilateral."""
    # Vetor unilateral da Frente AE (m = 4): C1, C2, C3, C4
    one_sided = independent_bh_fdr([0.405743, 0.878901, 1.0, 0.977528], alpha=0.05)
    assert one_sided["m"] == 4
    assert one_sided["adjusted_p_values"] == [1.0, 1.0, 1.0, 1.0]
    assert one_sided["rejected"] == [False, False, False, False]

    # Vetor bilateral da Frente AF (m = 4): C1, C2, C3, C4
    two_sided = independent_bh_fdr([0.811486, 0.244694, 0.002497, 0.047441], alpha=0.05)
    assert two_sided["m"] == 4
    assert abs(two_sided["adjusted_p_values"][2] - 0.009988) <= 1e-6  # C3: 0.002497 * 4 / 1
    assert abs(two_sided["adjusted_p_values"][3] - 0.094882) <= 1e-6  # C4: 0.047441 * 4 / 2
    assert abs(two_sided["adjusted_p_values"][1] - 0.326259) <= 1e-6  # C2: 0.244694 * 4 / 3
    assert abs(two_sided["adjusted_p_values"][0] - 0.811486) <= 1e-6  # C1: 0.811486 * 4 / 4
    assert two_sided["rejected"] == [False, False, True, False]

    # Monotonicidade step-up com p-valores ordenados arbitrariamente
    mono = independent_bh_fdr([0.04, 0.03, 0.01, 0.50], alpha=0.05)
    assert mono["adjusted_p_values"] == [0.053333, 0.053333, 0.04, 0.5]
    assert mono["rejected"] == [False, False, True, False]


def test_paired_block_bootstrap_reconciles_one_sided_vs_two_sided_and_ci95():
    """Demonstra matematicamente por que degradação (Δ < 0) gera IC95 < 0 e p_one_sided_sup ≈ 1.0."""
    rng = np.random.default_rng(42)
    n = 1000
    base = rng.binomial(1, 0.55, size=n).astype(np.float64)
    # Candidato claramente pior (seleciona subset com taxa ~0.40)
    cand = np.full(n, np.nan, dtype=np.float64)
    sel = np.arange(0, n, 2)
    cand[sel] = rng.binomial(1, 0.40, size=len(sel)).astype(np.float64)

    res = independent_paired_block_bootstrap_dual_sided(base, cand, block_len=10, n_boot=400, seed=20261227)
    assert res["delta"] < -0.05
    assert res["ci_direction"] == "NEGATIVE"
    assert res["ci_excludes_zero"] is True
    assert res["ci_95_two_sided"]["ucb"] < 0.0
    # Unilateral à direita (superioridade) deve ser ~1.0 (zero evidência de melhora)
    assert res["p_one_sided_superiority_gt0"] > 0.99
    # Unilateral à esquerda (degradação) e bilateral devem ser < 0.01
    assert res["p_one_sided_degradation_lt0"] < 0.01
    assert res["p_two_sided_neq0"] < 0.01
    assert res["two_sided_alpha05_consistent_with_ci95"] is True


def test_paired_block_bootstrap_requires_equal_length_and_deterministic_seed():
    """Verifica pareamento estrito por comprimento e reprodutibilidade determinística por seed."""
    with pytest.raises(ValueError):
        independent_paired_block_bootstrap_dual_sided(np.ones(10), np.ones(11))

    rng = np.random.default_rng(7)
    base = rng.binomial(1, 0.50, size=300).astype(np.float64)
    cand = base.copy()
    cand[::3] = np.nan
    r1 = independent_paired_block_bootstrap_dual_sided(base, cand, block_len=10, n_boot=200, seed=20261227)
    r2 = independent_paired_block_bootstrap_dual_sided(base, cand, block_len=10, n_boot=200, seed=20261227)
    assert r1 == r2


def test_coverage_and_selection_bias_audit():
    """Verifica detecção de concentração 100% em H1 para C2/C4 e viés de composição temporal."""
    # Constrói estrutura mínima equivalente ao global_comparison da Frente AE
    mock_gc = {
        "C0_BASELINE": {
            "total_opportunities": 82620,
            "signals_emitted": 82620,
            "abstentions": 0,
            "coverage": 1.0,
            "paired_vs_baseline": {"delta": 0.0},
            "by_asset": {"BTCUSDT": {"signals": 27540}, "ETHUSDT": {"signals": 27540}, "SOLUSDT": {"signals": 27540}},
            "by_timeframe": {"M5": {"signals": 58320}, "M15": {"signals": 19440}, "H1": {"signals": 4860, "hit_rate": 0.492586, "delta_vs_baseline": 0.0}},
            "by_fold": {"0": {"signals": 16524}, "1": {"signals": 16524}, "2": {"signals": 16524}, "3": {"signals": 16524}, "4": {"signals": 16524}},
        },
        "C1_QUALITY": {
            "total_opportunities": 82620,
            "signals_emitted": 82488,
            "abstentions": 132,
            "coverage": 0.998402,
            "paired_vs_baseline": {"delta": 0.000017},
            "by_asset": {"BTCUSDT": {"signals": 27496}, "ETHUSDT": {"signals": 27496}, "SOLUSDT": {"signals": 27496}},
            "by_timeframe": {"M5": {"signals": 58233}, "M15": {"signals": 19410}, "H1": {"signals": 4845, "delta_vs_baseline": -0.001159}},
            "by_fold": {"0": {"signals": 16524}, "1": {"signals": 16524}, "2": {"signals": 16482}, "3": {"signals": 16434}, "4": {"signals": 16524}},
        },
        "C2_UNCERTAINTY": {
            "total_opportunities": 82620,
            "signals_emitted": 1207,
            "abstentions": 81413,
            "coverage": 0.014609,
            "paired_vs_baseline": {"delta": -0.013531},
            "by_asset": {"BTCUSDT": {"signals": 0}, "ETHUSDT": {"signals": 909}, "SOLUSDT": {"signals": 298}},
            "by_timeframe": {"M5": {"signals": 0}, "M15": {"signals": 0}, "H1": {"signals": 1207, "delta_vs_baseline": -0.002943}},
            "by_fold": {"0": {"signals": 605}, "1": {"signals": 0}, "2": {"signals": 305}, "3": {"signals": 297}, "4": {"signals": 0}},
        },
        "C3_STRUCTURAL": {
            "total_opportunities": 82620,
            "signals_emitted": 27469,
            "abstentions": 55151,
            "coverage": 0.332474,
            "paired_vs_baseline": {"delta": -0.020922},
            "by_asset": {"BTCUSDT": {"signals": 9299}, "ETHUSDT": {"signals": 8751}, "SOLUSDT": {"signals": 9419}},
            "by_timeframe": {"M5": {"signals": 19953}, "M15": {"signals": 6235}, "H1": {"signals": 1281, "delta_vs_baseline": -0.019149}},
            "by_fold": {"0": {"signals": 4843}, "1": {"signals": 4953}, "2": {"signals": 6011}, "3": {"signals": 6065}, "4": {"signals": 5597}},
        },
        "C4_COMBINED": {
            "total_opportunities": 82620,
            "signals_emitted": 303,
            "abstentions": 82317,
            "coverage": 0.003667,
            "paired_vs_baseline": {"delta": -0.047729},
            "by_asset": {"BTCUSDT": {"signals": 0}, "ETHUSDT": {"signals": 235}, "SOLUSDT": {"signals": 68}},
            "by_timeframe": {"M5": {"signals": 0}, "M15": {"signals": 0}, "H1": {"signals": 303, "delta_vs_baseline": -0.037141}},
            "by_fold": {"0": {"signals": 157}, "1": {"signals": 0}, "2": {"signals": 20}, "3": {"signals": 126}, "4": {"signals": 0}},
        },
    }
    cov_audit = audit_coverage_and_selection_bias(mock_gc)
    assert cov_audit["abstentions_never_counted_as_win_verified"] is True
    for cname in ("C2_UNCERTAINTY", "C4_COMBINED"):
        pc = cov_audit["per_config"][cname]
        assert pc["concentrated_100pct_in_h1"] is True
        assert pc["zero_signal_assets"] == ["BTCUSDT"]
        assert pc["zero_signal_timeframes"] == ["M5", "M15"]
        assert pc["zero_signal_folds"] == ["1", "4"]
        assert abs(pc["timeframe_composition_shift_pp"] - (-1.0588)) < 1e-3
        assert pc["selection_bias_risk"] == "EXTREME_CONCENTRATION_AND_SELECTION_BIAS"


def test_economic_reproduction_unknown_costs_and_zero_approved():
    """Verifica EV bruto/líquido, custos UNKNOWN nunca zerados e 0/5 aprovações econômicas."""
    mock_gc = {
        cname: {
            "gross_ev_bps": cfg["gross_ev_bps"],
            "net_ev_observed_bps": cfg["net_ev_observed_bps"],
            "ev_ci_95_observed_bps": {"lcb": cfg["ev_lcb_95_observed_bps"], "ucb": cfg["net_ev_observed_bps"] + 1.0},
            "economic_assessment": {
                "economically_approved": False,
                "economic_verdict": "REPROVADA_ECONOMICAMENTE",
                "unknown_costs_treated_as_zero": False,
            },
        }
        for cname, cfg in AUDITED_FRONT_AE_CONFIGURATIONS.items()
    }
    econ = audit_economic_reproduction(mock_gc, dict(UNOBSERVED_COSTS_TAXONOMY))
    assert econ["all_five_unobserved_costs_explicitly_unknown"] is True
    assert econ["unknown_costs_treated_as_zero"] is False
    assert econ["economically_approved_count"] == 0
    assert econ["economically_rejected_count"] == 5
    for cname, item in econ["per_config"].items():
        assert item["net_ev_observed_bps"] < 0.0
        assert item["ev_lcb_95_positive"] is False
        assert item["observed_cost_wedge_bps"] > 8.0
        for sens in item["sensitivity_under_additional_unknown_costs"].values():
            assert sens["economically_viable"] is False


def test_transferability_limits_and_anti_promotion_guard():
    """Garante isolamento de domínio e bloqueio de promoção de filtros reprovados/não comprovados."""
    limits = build_transferability_limits()
    assert limits["evaluated_domain"] == "CRYPTO_FUTURES"
    assert limits["proves_xglobal_performance"] is False
    assert limits["proves_otc_performance"] is False
    assert limits["proves_live_execution_performance"] is False
    assert limits["xglobal_api_or_docs_dependency"] is False
    assert "XGLOBAL" in limits["non_transferable_domains"]
    assert "OTC" in limits["non_transferable_domains"]

    for cname, cls in (
        ("C1_QUALITY", "NÃO COMPROVADA"),
        ("C2_UNCERTAINTY", "NÃO COMPROVADA"),
        ("C3_STRUCTURAL", "REPROVADA"),
        ("C4_COMBINED", "REPROVADA"),
    ):
        g = guard_against_filter_promotion(cname, cls, claimed_as_proven_improvement=True)
        assert g["blocked"] is True
        assert g["promotion_allowed"] is False
        assert g["operational_decision"] == "AGUARDAR"


def test_locks_and_evidence_center_integration_asgi(tmp_path: Path, monkeypatch):
    """Valida as 12 travas, hashes protegidos e integração da Frente AE/AF em /api/evidence-center."""
    locks = get_front_af_lock_state()
    assert locks["REAL_ORDERS"] == 0
    assert locks["LIVE_EXECUTION"] == "DISABLED"
    assert locks["LIVE_COLLECTION_ENABLED"] is False
    assert locks["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert locks["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert locks["PAID_MANDATORY_DEPENDENCY"] is False
    assert locks["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert locks["SYNTHETIC_DATA"] == "PROHIBITED"
    assert locks["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert locks["predictive_influence_authorized"] is False
    assert locks["can_override_operational_contract"] is False
    assert locks["can_change_decision_from_aguardar"] is False
    assert locks["DECISION"] == DECISION == "AGUARDAR"

    # Verifica payload direto e via ASGI
    payload = build_evidence_center_payload()
    ae_audit = payload["front_ae_selective_accuracy_audit"]
    assert ae_audit["audited_pr_number"] == FRONT_AF_BASE_PR == 100
    assert ae_audit["audited_commit_sha"] == FRONT_AF_BASE_COMMIT
    assert ae_audit["operational_decision"] == "AGUARDAR"
    assert ae_audit["anti_promotion_guard"]["rejected_or_unproven_filters_blocked_from_promotion"] is True
    assert ae_audit["anti_promotion_guard"]["visual_overlays_r1_r5_strictly_descriptive"] is True
    assert ae_audit["anti_promotion_guard"]["proven_accuracy_improvements_count"] == 0
    for cname, cfg in ae_audit["configurations"].items():
        assert cfg["classification"] in ALLOWED_EVIDENCE_CLASSIFICATIONS
        assert cfg["promoted_as_improvement"] is False

    # Integração HTTP autenticada em /api/evidence-center
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", "senha-teste-af")
    app = build_app(store=Store(tmp_path / "titan_af.db"))
    client = TestClient(app)

    assert client.get("/api/evidence-center").status_code == 401
    token = base64.b64encode(b"titan:senha-teste-af").decode("ascii")
    resp = client.get("/api/evidence-center", headers={"Authorization": f"Basic {token}"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["decision"] == "AGUARDAR"
    assert data["front_ae_selective_accuracy_audit"]["audited_pr_number"] == 100
    assert data["front_ae_selective_accuracy_audit"]["configurations"]["C3_STRUCTURAL"]["classification"] == "REPROVADA"
    assert data["front_ae_selective_accuracy_audit"]["configurations"]["C4_COMBINED"]["classification"] == "REPROVADA"
    assert data["front_ae_selective_accuracy_audit"]["configurations"]["C1_QUALITY"]["classification"] == "NÃO COMPROVADA"
    assert data["front_ae_selective_accuracy_audit"]["configurations"]["C2_UNCERTAINTY"]["classification"] == "NÃO COMPROVADA"
    assert data["visual_overlays_policy"]["visual_overlays_descriptive_only"] is True

    # Integridade dos arquivos protegidos
    prot = verify_protected_files_integrity()
    assert prot["all_present_match"] is True


def test_deterministic_reproduction_against_local_front_ae_artifact():
    """Quando o artefato offline local da Frente AE existe, valida 100% dos números sem alterá-lo."""
    if not DEFAULT_FRONT_AE_ARTIFACT_PATH.exists():
        pytest.skip("Artefato offline local /workspace/gb130-front-ae-audit/results.json ausente neste runner CI.")

    sha_before = compute_file_sha256(DEFAULT_FRONT_AE_ARTIFACT_PATH)
    report = run_independent_front_af_audit(DEFAULT_FRONT_AE_ARTIFACT_PATH, reproduce_from_raw=False)
    sha_after = compute_file_sha256(DEFAULT_FRONT_AE_ARTIFACT_PATH)

    assert sha_before == sha_after
    assert report["final_decision"] == "AGUARDAR"
    for cname, d in report["denominators_audit"].items():
        assert d["all_checks_passed"] is True, cname
    assert report["economic_audit"]["economically_approved_count"] == 0
    assert report["economic_audit"]["all_five_unobserved_costs_explicitly_unknown"] is True
    assert report["coverage_and_abstention_audit"]["abstentions_never_counted_as_win_verified"] is True

    # Confere consistência dos valores consolidados contra o artefato original
    orig = json.loads(DEFAULT_FRONT_AE_ARTIFACT_PATH.read_text(encoding="utf-8"))
    rec = build_audited_front_ae_evidence_record()
    assert rec["reproducibility_sha256"] == orig["reproducibility_sha256"]
    for cname, cfg in rec["configurations"].items():
        o = orig["global_comparison"][cname]
        assert cfg["signals_emitted"] == o["signals_emitted"]
        assert cfg["abstentions"] == o["abstentions"]
        assert cfg["wins"] == o["wins"]
        assert cfg["losses"] == o["losses"]
        assert cfg["ties"] == o["ties"]
        assert cfg["unresolved"] == o["unresolved"]
        assert abs(cfg["hit_rate"] - o["hit_rate"]) <= 1e-6
        assert abs(cfg["net_ev_observed_bps"] - o["net_ev_observed_bps"]) <= 1e-6
