"""Testes obrigatórios da Frente AA — Consolidação de Evidências, Governança e Prontidão Web."""

from __future__ import annotations

import base64
import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.front_aa_evidence_governance import (
    COST_INTERPRETATION_REVIEW,
    CURRENT_EVIDENCE_CONTRACT_STATES,
    EVIDENCE_STATE_NAMES,
    FRONT_AA_LOCK_STATE,
    FRONTS_B_TO_Z_REGISTRY,
    FRONTS_HISTORICAL_NOTES,
    LATENCY_METHODOLOGICAL_CORRECTION,
    NON_EQUIVALENCE_RULES,
    READINESS_DIMENSIONS,
    READINESS_MATRIX,
    attempt_state_promotion,
    build_evidence_center_payload,
    validate_fronts_registry,
    validate_no_domain_extrapolation,
    validate_readiness_separation,
    verify_protected_files_integrity,
)
from app.main import build_app
from app.store import Store


def test_fronts_b_to_z_registry_integrity_and_pr_commit_traceability():
    validation = validate_fronts_registry(FRONTS_B_TO_Z_REGISTRY)
    assert validation["valid"] is True, validation["errors"]
    assert validation["count"] == 24  # B..E + G..Z (F não existiu na história)
    assert "F" in FRONTS_HISTORICAL_NOTES
    assert "NOT_CREATED_IN_HISTORY" in FRONTS_HISTORICAL_NOTES["F"]

    pr_numbers = [r["pr_number"] for r in FRONTS_B_TO_Z_REGISTRY]
    assert pr_numbers == list(range(74, 98))

    # UNVERIFIED nunca pode presumir aprovação
    bad_registry = [dict(FRONTS_B_TO_Z_REGISTRY[0], approval_status="UNVERIFIED", result="APPROVED")]
    bad_val = validate_fronts_registry(bad_registry)
    assert bad_val["valid"] is False


def test_evidence_contract_no_automatic_promotion_and_tech_econ_separation():
    assert set(CURRENT_EVIDENCE_CONTRACT_STATES.keys()) == set(EVIDENCE_STATE_NAMES)
    assert CURRENT_EVIDENCE_CONTRACT_STATES["CODE_TESTED"]["status"] == "SATISFIED"
    assert CURRENT_EVIDENCE_CONTRACT_STATES["CAUSALITY_VALIDATED"]["status"] == "SATISFIED"
    assert CURRENT_EVIDENCE_CONTRACT_STATES["STATISTICALLY_SUPPORTED"]["status"] == "NOT_SATISFIED"
    assert CURRENT_EVIDENCE_CONTRACT_STATES["ECONOMICALLY_SUPPORTED"]["status"] == "NOT_SATISFIED"
    assert CURRENT_EVIDENCE_CONTRACT_STATES["EXECUTION_COSTS_KNOWN"]["status"] == "NOT_SATISFIED"
    assert CURRENT_EVIDENCE_CONTRACT_STATES["OPERATIONALLY_AUTHORIZED"]["status"] == "BLOCKED"

    # Nenhum estado promove automaticamente o próximo
    for st in CURRENT_EVIDENCE_CONTRACT_STATES.values():
        assert st["auto_promotes_next"] is False

    # Regras obrigatórias de não-equivalência (7)
    assert len(NON_EQUIVALENCE_RULES) == 7

    # Tentativa sem aprovação humana e mesmo com aprovação humana não promove operação real
    res_auto = attempt_state_promotion(CURRENT_EVIDENCE_CONTRACT_STATES, "OPERATIONALLY_AUTHORIZED", explicit_human_approval=False)
    assert res_auto["promoted"] is False
    assert res_auto["auto_promotion_allowed"] is False
    assert res_auto["operational_decision"] == "AGUARDAR"

    res_human = attempt_state_promotion(CURRENT_EVIDENCE_CONTRACT_STATES, "OPERATIONALLY_AUTHORIZED", explicit_human_approval=True)
    assert res_human["promoted"] is False
    assert res_human["operational_decision"] == "AGUARDAR"
    assert any("PREREQUISITE_NOT_SATISFIED" in r for r in res_human["blocking_reasons"])


def test_latency_methodological_correction_without_altering_front_z():
    corr = LATENCY_METHODOLOGICAL_CORRECTION
    assert corr["latency_measurement_status"] == "UNKNOWN"
    assert corr["tested_discrete_delays"] == [0, 1, 2]
    assert corr["all_tested_delay_scenarios_economically_negative"] is True
    assert corr["continuous_latency_threshold"] == "NOT_ESTIMABLE"
    assert corr["original_front_z_results_modified"] is False
    assert "0 ms" in corr["supersedes_statement"]


def test_costs_preserve_unknown_never_zero_and_prevent_double_counting():
    payload = build_evidence_center_payload()
    costs = payload["section_d_costs"]
    assert costs["unknown_never_zero"] is True
    assert costs["total_true_cost_bps"] is None
    assert costs["total_true_cost_status"] == "UNKNOWN"
    assert "ROUND_TRIP_FULL_SPREAD" in costs["spread_convention"]
    assert COST_INTERPRETATION_REVIEW["double_counting_prevented"] is True
    assert COST_INTERPRETATION_REVIEW["unknown_converted_to_zero"] is False

    for item in costs["categories"]["UNKNOWN"]:
        assert item["value"] is None
        assert "UNKNOWN" in item["display"]
    for item in costs["categories"]["UNAVAILABLE"]:
        assert item["value"] is None
        assert "UNAVAILABLE" in item["display"]


def test_domain_isolation_and_readiness_separation():
    # CRYPTO_FUTURES não pode extrapolar para OTC nem outros domínios
    for target in ("XGLOBAL_OTC", "CRYPTO_SPOT", "FX_SPOT", "CONVENTIONAL_OTHER"):
        check = validate_no_domain_extrapolation("CRYPTO_FUTURES", target)
        assert check["transfer_allowed"] is False

    same = validate_no_domain_extrapolation("CRYPTO_FUTURES", "CRYPTO_FUTURES")
    assert same["transfer_allowed"] is True

    # Matriz de prontidão: 7 dimensões separando Web de Financeira/Operacional
    assert len(READINESS_MATRIX) == len(READINESS_DIMENSIONS) == 7
    sep = validate_readiness_separation(READINESS_MATRIX)
    assert sep["valid"] is True
    assert sep["web_implies_financial_readiness"] is False


def test_locks_and_aguardar_preserved():
    assert FRONT_AA_LOCK_STATE["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert FRONT_AA_LOCK_STATE["PAID_MANDATORY_DEPENDENCY"] is False
    assert FRONT_AA_LOCK_STATE["REAL_ORDERS"] == 0
    assert FRONT_AA_LOCK_STATE["LIVE_EXECUTION"] == "DISABLED"
    assert FRONT_AA_LOCK_STATE["LIVE_COLLECTION_ENABLED"] is False
    assert FRONT_AA_LOCK_STATE["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert FRONT_AA_LOCK_STATE["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert FRONT_AA_LOCK_STATE["SYNTHETIC_DATA"] == "PROHIBITED"
    assert FRONT_AA_LOCK_STATE["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert FRONT_AA_LOCK_STATE["predictive_influence_authorized"] is False
    assert FRONT_AA_LOCK_STATE["can_override_operational_contract"] is False
    assert FRONT_AA_LOCK_STATE["can_change_decision_from_aguardar"] is False
    assert FRONT_AA_LOCK_STATE["DECISION"] == "AGUARDAR"


def test_protected_files_hashes_match_without_reading_holdout():
    report = verify_protected_files_integrity()
    assert report["all_present_match"] is True
    for rel in ("backend/app/http_auth.py", "render.yaml", "backend/requirements.txt"):
        assert report["files"][rel]["exists"] is True
        assert report["files"][rel]["match"] is True


def test_evidence_center_http_endpoint_auth_and_payload(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", "senha-teste-aa")
    app = build_app(store=Store(tmp_path / "titan_aa.db"))
    client = TestClient(app)

    # Protegido por autenticação existente (sem alterar http_auth.py)
    unauth = client.get("/api/evidence-center")
    assert unauth.status_code == 401

    token = base64.b64encode(b"titan:senha-teste-aa").decode("ascii")
    resp = client.get("/api/evidence-center", headers={"Authorization": f"Basic {token}"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["decision"] == "AGUARDAR"
    assert data["render_target"] == "TITAN_INTERNAL_UI_ONLY"
    assert data["xglobal_interface_modified"] is False
    assert data["paid_or_paywall_required"] is False
    assert data["visual_overlays_policy"]["visual_overlays_descriptive_only"] is True
    assert data["section_b_predictive_evidence"]["hypotheses_evaluated"] == 24
    assert data["section_b_predictive_evidence"]["hypotheses_approved"] == 0
    assert data["section_c_data_quality"]["bars_observed"] == 388350
    assert data["section_c_data_quality"]["bars_stale"] == 450
    assert data["latency_methodological_correction"]["continuous_latency_threshold"] == "NOT_ESTIMABLE"
    assert len(data["readiness_matrix"]) == 7
    assert len(data["fronts_registry"]) == 24
