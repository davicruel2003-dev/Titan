"""Testes da Frente AG — Congelamento Científico, Consolidação das Evidências e Preparação para Revisão Humana."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.front_aa_evidence_governance import (
    FRONT_AA_LOCK_STATE,
    PROTECTED_FILES_EXPECTED_SHA256,
    build_evidence_center_payload,
    validate_fronts_registry,
    verify_protected_files_integrity,
)
from app.front_ag_scientific_freeze import (
    CONSOLIDATED_CONFIG_CLASSIFICATIONS,
    CORE_REFERENCE_PRS,
    FRONT_AG_BASE_COMMIT,
    FRONT_AG_BASE_PR,
    FRONT_AG_BRANCH,
    FRONT_AG_PERMANENT_LOCKS,
    NON_PROMOTION_POLICY,
    ORIGIN_MAIN_SHA_AT_AUDIT,
    PR_CONSOLIDATION_INVENTORY,
    PREDICTIVE_RESEARCH_FREEZE_RECORD,
    UNIFIED_READINESS_MATRIX,
    UNIFIED_READINESS_STATE_ORDER,
    WEB_AVAILABILITY_DIAGNOSIS,
    attempt_unified_matrix_promotion,
    build_front_ag_evidence_record,
    evaluate_promotion_request,
)
from app.main import build_app
from app.store import Store


def test_scientific_freeze_record_and_c0_to_c4_classifications():
    """Valida o congelamento formal da pesquisa preditiva e a classificação consolidada C0–C4."""
    rec = PREDICTIVE_RESEARCH_FREEZE_RECORD
    assert rec["cycle_status"] == "FROZEN_FORMALLY_CLOSED"
    assert rec["authoritative_base_pr"] == FRONT_AG_BASE_PR == 101
    assert rec["authoritative_base_commit"] == FRONT_AG_BASE_COMMIT == "23b495e978d8abd6916ff26ddef335e3e59629e8"
    assert rec["economically_approved_count"] == 0
    assert rec["total_configurations_audited"] == 5
    assert rec["all_net_ev_negative"] is True
    assert rec["predictive_influence_authorized"] is False
    assert rec["operational_decision"] == "AGUARDAR"

    expected_cls = {
        "C0_BASELINE": "BASELINE",
        "C1_QUALITY": "NÃO COMPROVADA",
        "C2_UNCERTAINTY": "NÃO COMPROVADA",
        "C3_STRUCTURAL": "REPROVADA",
        "C4_COMBINED": "REPROVADA",
    }
    assert set(CONSOLIDATED_CONFIG_CLASSIFICATIONS.keys()) == set(expected_cls.keys())
    for name, cls in expected_cls.items():
        cfg = CONSOLIDATED_CONFIG_CLASSIFICATIONS[name]
        assert cfg["classification"] == cls
        assert cfg["ev_net_bps"] < 0.0
        assert cfg["ev_net_lcb95_bps"] < 0.0
        assert cfg["economically_approved"] is False
        assert cfg["predictive_promotion_allowed"] is False

    # Não-transferibilidade e custos UNKNOWN nunca zerados
    for domain in ("OTC", "XGLOBAL", "BINARY_OPTIONS", "LIVE_EXECUTION"):
        assert domain in rec["non_transferable_domains"]
    for cost_key in (
        "slippage_bps",
        "sub_bar_latency_ms",
        "market_impact_bps",
        "orderbook_depth_l2_plus",
        "real_execution_fills",
    ):
        assert rec["unknown_execution_costs"][cost_key] == "UNKNOWN"


def test_non_promotion_policy_and_programmatic_guard():
    """Garante que nenhum filtro/indicador/configuração possa ser promovido sem evidência prospectiva e sem violar travas."""
    assert NON_PROMOTION_POLICY["preserves_negative_results"] is True
    assert NON_PROMOTION_POLICY["deletes_historical_experiments"] is False
    assert NON_PROMOTION_POLICY["overlays_r1_to_r5_strictly_descriptive"] is True
    assert len(NON_PROMOTION_POLICY["required_criteria"]) == 7

    # Recusa promoção de C1–C4 sem critérios
    for cname in ("C1_QUALITY", "C2_UNCERTAINTY", "C3_STRUCTURAL", "C4_COMBINED"):
        res = evaluate_promotion_request(cname)
        assert res["promotion_approved"] is False
        assert res["auto_promotion_allowed"] is False
        assert res["operational_decision"] == "AGUARDAR"
        assert any(r.startswith("FROZEN_CYCLE_CLASSIFICATION:") for r in res["blocking_reasons"])

    # Mesmo passando todos os critérios booleanos como True, as travas permanentes bloqueiam promoção
    res_full = evaluate_promotion_request(
        "C3_STRUCTURAL",
        independent_replication=True,
        prospective_out_of_sample=True,
        statistically_valid_after_multiple_testing=True,
        economically_positive_net_ev_lcb95=True,
        execution_costs_measured_not_unknown=True,
        same_target_market_domain=True,
        explicit_human_approval=True,
    )
    assert res_full["promotion_approved"] is False
    assert res_full["operational_decision"] == "AGUARDAR"
    assert "PERMANENT_LOCK:predictive_influence_authorized=False" in res_full["blocking_reasons"]
    assert "PERMANENT_LOCK:can_change_decision_from_aguardar=False" in res_full["blocking_reasons"]


def test_unified_seven_state_readiness_matrix_and_no_auto_promotion():
    """Valida a Matriz Única de Prontidão (7 estados obrigatórios, 4 campos por estado e zero promoção automática)."""
    expected_states = (
        "CODE_TESTED",
        "DATA_VALIDATED",
        "CAUSALITY_VALIDATED",
        "STATISTICALLY_SUPPORTED",
        "ECONOMICALLY_SUPPORTED",
        "EXECUTION_COSTS_KNOWN",
        "OPERATIONALLY_AUTHORIZED",
    )
    assert UNIFIED_READINESS_STATE_ORDER == expected_states
    assert tuple(UNIFIED_READINESS_MATRIX.keys()) == expected_states

    for state in expected_states:
        entry = UNIFIED_READINESS_MATRIX[state]
        assert entry["current_status"] in {"SATISFIED", "PARTIALLY_SATISFIED", "NOT_SATISFIED", "BLOCKED"}
        for field in ("supporting_evidence", "pending_requirement", "responsible_authorizer"):
            assert field in entry
            assert isinstance(entry[field], str) and len(entry[field].strip()) > 10
        assert entry["auto_promotes_next"] is False

        # Testa tentativa de promoção automática e com aprovação humana
        auto_attempt = attempt_unified_matrix_promotion(state, explicit_human_approval=False)
        assert auto_attempt["promoted"] is False
        assert auto_attempt["auto_promotion_allowed"] is False
        assert auto_attempt["operational_decision"] == "AGUARDAR"
        assert any("AUTOMATIC_PROMOTION_PROHIBITED" in r for r in auto_attempt["blocking_reasons"])

    assert UNIFIED_READINESS_MATRIX["CODE_TESTED"]["current_status"] == "SATISFIED"
    assert UNIFIED_READINESS_MATRIX["DATA_VALIDATED"]["current_status"] == "PARTIALLY_SATISFIED"
    assert UNIFIED_READINESS_MATRIX["CAUSALITY_VALIDATED"]["current_status"] == "SATISFIED"
    assert UNIFIED_READINESS_MATRIX["STATISTICALLY_SUPPORTED"]["current_status"] == "NOT_SATISFIED"
    assert UNIFIED_READINESS_MATRIX["ECONOMICALLY_SUPPORTED"]["current_status"] == "NOT_SATISFIED"
    assert UNIFIED_READINESS_MATRIX["EXECUTION_COSTS_KNOWN"]["current_status"] == "NOT_SATISFIED"
    assert UNIFIED_READINESS_MATRIX["OPERATIONALLY_AUTHORIZED"]["current_status"] == "BLOCKED"

    op_attempt = attempt_unified_matrix_promotion("OPERATIONALLY_AUTHORIZED", explicit_human_approval=True)
    assert op_attempt["promoted"] is False
    assert op_attempt["operational_decision"] == "AGUARDAR"
    assert any("PERMANENT_LOCK:can_change_decision_from_aguardar=False" in r for r in op_attempt["blocking_reasons"])

    with pytest.raises(ValueError):
        attempt_unified_matrix_promotion("UNKNOWN_STATE")


def test_pr_consolidation_inventory_and_chain_dependencies():
    """Valida inventário verificável das PRs #98–#101, encadeamento e ausência de merges/presunções sobre main."""
    inv = PR_CONSOLIDATION_INVENTORY
    assert inv["origin_main_sha"] == ORIGIN_MAIN_SHA_AT_AUDIT == "a2540ccfb1d81095f639d134014fc9cbfbaea036"
    assert inv["total_open_prs_before_front_ag"] == 82
    assert inv["main_linear_chain_45_to_101_count"] == 55
    assert inv["out_of_chain_open_prs_count"] == 27
    assert inv["main_linear_chain_45_to_101_count"] + inv["out_of_chain_open_prs_count"] == inv["total_open_prs_before_front_ag"]
    assert inv["assumed_merged_to_main"] is False
    assert inv["actions_executed"] == []
    assert inv["merge_tree_pr101_vs_origin_main_clean"] is True

    # Verifica encadeamento estrito #98 -> #99 -> #100 -> #101
    prs = {p["pr_number"]: p for p in CORE_REFERENCE_PRS}
    assert list(prs.keys()) == [98, 99, 100, 101]
    assert prs[98]["head_commit"] == "5fcc82e041c17f7b9c73dd8c5abf6d1c75490ee7"
    assert prs[99]["head_commit"] == "d54dd0fc86c13ec47acda876f3c320eec722afb5"
    assert prs[100]["head_commit"] == "1198ca434818b3c9868e4b2f100d09751d8e4515"
    assert prs[101]["head_commit"] == "23b495e978d8abd6916ff26ddef335e3e59629e8"
    assert prs[99]["depends_on_pr"] == 98
    assert prs[100]["depends_on_pr"] == 99
    assert prs[101]["depends_on_pr"] == 100
    for pr in CORE_REFERENCE_PRS:
        assert pr["state"] == "OPEN"
        assert pr["draft_state"] == "DRAFT"
        assert pr["merged_to_main"] is False

    # Plano sugerido de revisão humana sem ações executadas
    assert len(inv["suggested_human_review_plan"]) == 5
    for step in inv["suggested_human_review_plan"]:
        assert step["action_requires_human"] is True
        assert step["executed"] is False


def test_web_availability_diagnosis_separates_facts_from_pending():
    """Confirma diagnóstico de disponibilidade web sem intervenções na produção e sem inventar disponibilidade."""
    diag = WEB_AVAILABILITY_DIAGNOSIS
    assert diag["production_interventions_executed"] == []
    assert diag["render_modified"] is False
    assert diag["neon_modified"] is False
    assert diag["github_pages_modified"] is False
    assert diag["dns_or_billing_modified"] is False
    assert diag["keep_alive_enabled"] is False
    assert diag["availability_invented"] is False

    facts = diag["verified_facts"]
    assert facts["public_app_url"] == "https://titan-vision-ai.onrender.com"
    assert facts["last_verified_http_status"] == 503
    assert "2026-12-27" in facts["last_verified_timestamp_brt"]
    assert "evt-dcog268ae00c739arsvg" in facts["known_quota_or_billing_limitation"]
    assert facts["published_main_branch_sha"] == ORIGIN_MAIN_SHA_AT_AUDIT
    assert facts["tested_branch_head_sha_front_af"] == FRONT_AG_BASE_COMMIT

    pending = diag["pending_verifications"]
    assert "2026-12-31 21:05 BRT" in pending["front_ad_scheduled_check"]
    assert "2027-01-01 00:00 UTC" in pending["front_ad_scheduled_check"]


def test_twelve_permanent_locks_and_protected_hashes():
    """Confirma preservação integral das 12 travas permanentes e dos 5 hashes protegidos."""
    expected_locks = {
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
    for key, val in expected_locks.items():
        assert FRONT_AG_PERMANENT_LOCKS[key] == val
        assert FRONT_AA_LOCK_STATE[key] == val

    assert len(PROTECTED_FILES_EXPECTED_SHA256) == 5
    prot = verify_protected_files_integrity()
    assert prot["all_present_match"] is True


def test_evidence_center_integration_and_asgi_endpoint(tmp_path: Path, monkeypatch):
    """Valida a integração limpa da Frente AG na Central de Evidências sem quebrar PasswordGate nem R1–R5."""
    # Integridade histórica das Frentes B..Z preservada
    reg = validate_fronts_registry()
    assert reg["valid"] is True
    assert reg["count"] == 24

    payload = build_evidence_center_payload()
    assert payload["decision"] == "AGUARDAR"
    assert "front_ae_selective_accuracy_audit" in payload
    assert "front_ag_scientific_freeze" in payload

    ag = payload["front_ag_scientific_freeze"]
    assert ag["front_id"] == "AG"
    assert ag["branch"] == FRONT_AG_BRANCH
    assert ag["base_pr_number"] == 101
    assert ag["base_commit_sha"] == FRONT_AG_BASE_COMMIT
    assert ag["overlays_r1_to_r5_strictly_descriptive"] is True
    assert ag["password_gate_unchanged"] is True
    assert ag["operational_decision"] == "AGUARDAR"
    assert ag["unified_readiness_matrix"]["auto_promotion_allowed"] is False

    # Endpoint ASGI autenticado com PasswordGate preservado
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", "senha-teste-ag")
    app = build_app(store=Store(tmp_path / "titan_ag.db"))
    client = TestClient(app)

    assert client.get("/api/evidence-center").status_code == 401
    token = base64.b64encode(b"titan:senha-teste-ag").decode("ascii")
    resp = client.get("/api/evidence-center", headers={"Authorization": f"Basic {token}"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["decision"] == "AGUARDAR"
    assert data["visual_overlays_policy"]["visual_overlays_descriptive_only"] is True
    assert data["front_ag_scientific_freeze"]["predictive_research_freeze"]["cycle_status"] == "FROZEN_FORMALLY_CLOSED"
    assert data["front_ag_scientific_freeze"]["unified_readiness_matrix"]["state_order"] == list(
        UNIFIED_READINESS_STATE_ORDER
    )
    assert data["front_ag_scientific_freeze"]["web_availability_diagnosis"]["verified_facts"]["last_verified_http_status"] == 503
