"""Testes da Frente AM — gate operacional de 8 estados, contrato econômico, inventário e auditoria paper."""

from __future__ import annotations

import base64
import importlib
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.front_aa_evidence_governance import FRONT_AA_LOCK_STATE, build_evidence_center_payload
from app.front_am_operational_gate import (
    COST_COMPONENTS,
    ECONOMIC_VALIDATION_CONTRACT,
    FRONT_AM_PERMANENT_LOCKS,
    OPERATIONAL_GATE_STATES,
    SIMULATION_LABEL,
    audit_paper_trading_and_risk,
    audited_front_ae_af_economic_status,
    build_daily_reconciliation_snapshot,
    build_engine_inventory,
    build_front_am_evidence_record,
    compute_current_operational_state,
    evaluate_economic_candidate,
    evaluate_gate_path,
    evaluate_gate_transition,
    theoretical_break_even,
)

APP_DIR = Path(__file__).resolve().parents[1] / "app"
REVIEWER = {"actor_kind": "INDEPENDENT_AUDITOR", "promotion_basis": "STRUCTURED_EVIDENCE"}
KNOWN_COSTS = {c: 0.1 for c in COST_COMPONENTS}


def base_evidence(**over):
    ev = {
        "source_domain": "CRYPTO_FUTURES",
        "target_domain": "CRYPTO_FUTURES",
        "data_origin": "REAL_BINANCE_UM_FUTURES_OFFLINE",
        "reviewed_by_kind": "INDEPENDENT_AUDITOR",
        "technical_tests_passed": True,
        "ci_remote_green": True,
        "protected_files_intact": True,
        "permanent_locks_preserved": True,
        "real_data": True,
        "domain_identified": True,
        "train_test_separated": True,
        "anti_lookahead_verified": True,
        "purge_embargo_applied": True,
        "holdout_untouched": True,
        "data_quality_validated": True,
        "target_domain_data_validated": True,
        "out_of_sample": True,
        "walk_forward": True,
        "multiple_hypothesis_correction_passed": True,
        "bootstrap_confidence_interval": True,
        "temporal_stability": True,
        "independent_reproduction": True,
        "sufficient_sample": True,
        "costs_measured": True,
        "same_application_domain": True,
        "ev_lcb_95": 1.5,
        "costs": dict(KNOWN_COSTS),
        "risk_limits_verified": True,
        "exposure_limits_verified": True,
        "kill_switch_verified": True,
        "reconciliation_verified": True,
        "failure_logging_verified": True,
        "simulation_only_acknowledged": True,
        "all_prior_gates_evidence_reviewed": True,
    }
    ev.update(over)
    return ev


def human_approval(**over):
    rec = {
        "approver_kind": "INDEPENDENT_HUMAN",
        "explicit": True,
        "approver_id": "human-reviewer-fixture",
        "approval_record_id": "fixture-record-1",
        "approved_at_utc": "2026-12-27T00:00:00Z",
        "scope": "OPERATIONAL_AUTHORIZATION",
        "prior_gates_passed": list(OPERATIONAL_GATE_STATES[1:7]),
    }
    rec.update(over)
    return rec


def full_path():
    steps = []
    for target in OPERATIONAL_GATE_STATES[1:]:
        ev = base_evidence()
        if target == "AUTHORIZED":
            ev["human_approval"] = human_approval()
        steps.append({"to_state": target, "evidence": ev, "request": dict(REVIEWER)})
    return steps


def assert_locked(out):
    assert out["REAL_ORDERS"] == 0
    assert out["LIVE_EXECUTION"] == "DISABLED"
    assert out["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert out["LIVE_COLLECTION_ENABLED"] is False
    assert out["DECISION"] == "AGUARDAR"
    assert out["real_execution_enabled"] is False


# ---------------------------------------------------------------- estados
def test_exact_eight_states_in_order():
    assert OPERATIONAL_GATE_STATES == (
        "NOT_READY",
        "TECHNICALLY_READY",
        "DATA_VALIDATED",
        "STATISTICALLY_SUPPORTED",
        "ECONOMICALLY_SUPPORTED",
        "RISK_APPROVED",
        "HUMAN_APPROVAL_REQUIRED",
        "AUTHORIZED",
    )


def test_each_sequential_transition_accepts_complete_evidence():
    state = "NOT_READY"
    for target in OPERATIONAL_GATE_STATES[1:]:
        ev = base_evidence()
        if target == "AUTHORIZED":
            ev["human_approval"] = human_approval()
        res = evaluate_gate_transition(state, target, ev, request=REVIEWER)
        assert res["accepted"] is True, (state, target, res["reasons"])
        assert res["resulting_state"] == target
        assert_locked(res["operational_output"])
        state = target
    assert state == "AUTHORIZED"


def test_full_path_reaches_authorized_only_with_human_but_locks_remain():
    res = evaluate_gate_path(full_path())
    assert res["final_state"] == "AUTHORIZED"
    assert_locked(res["operational_output"])


@pytest.mark.parametrize("idx", range(0, 7))
def test_missing_evidence_is_fail_closed(idx):
    cur, tgt = OPERATIONAL_GATE_STATES[idx], OPERATIONAL_GATE_STATES[idx + 1]
    for ev in (None, {}):
        res = evaluate_gate_transition(cur, tgt, ev, request=REVIEWER)
        assert res["accepted"] is False
        assert res["resulting_state"] == cur
        assert "EVIDENCE_MISSING" in res["reasons"]


@pytest.mark.parametrize(
    "target,field",
    [
        ("TECHNICALLY_READY", "technical_tests_passed"),
        ("DATA_VALIDATED", "anti_lookahead_verified"),
        ("DATA_VALIDATED", "target_domain_data_validated"),
        ("STATISTICALLY_SUPPORTED", "multiple_hypothesis_correction_passed"),
        ("STATISTICALLY_SUPPORTED", "independent_reproduction"),
        ("ECONOMICALLY_SUPPORTED", "sufficient_sample"),
        ("ECONOMICALLY_SUPPORTED", "costs_measured"),
        ("RISK_APPROVED", "kill_switch_verified"),
        ("HUMAN_APPROVAL_REQUIRED", "all_prior_gates_evidence_reviewed"),
    ],
)
def test_missing_or_unknown_required_field_blocks(target, field):
    cur = OPERATIONAL_GATE_STATES[OPERATIONAL_GATE_STATES.index(target) - 1]
    ev = base_evidence()
    del ev[field]
    res = evaluate_gate_transition(cur, target, ev, request=REVIEWER)
    assert not res["accepted"] and f"REQUIRED_FIELD_MISSING:{field}" in res["reasons"]
    ev2 = base_evidence(**{field: "UNKNOWN"})
    res2 = evaluate_gate_transition(cur, target, ev2, request=REVIEWER)
    assert not res2["accepted"] and f"REQUIRED_FIELD_UNKNOWN:{field}" in res2["reasons"]
    ev3 = base_evidence(**{field: False})
    res3 = evaluate_gate_transition(cur, target, ev3, request=REVIEWER)
    assert not res3["accepted"] and res3["resulting_state"] == cur


def test_invalid_states_rejected():
    assert not evaluate_gate_transition("NOT_READY", "LIVE", base_evidence(), request=REVIEWER)["accepted"]
    assert evaluate_gate_transition("BOGUS", "TECHNICALLY_READY", base_evidence(), request=REVIEWER)["resulting_state"] == "NOT_READY"


# ---------------------------------------------------------------- anti-bypass
@pytest.mark.parametrize("kind", ["MODEL", "PREDICTOR", "PREDICTION_ENGINE", "ENGINE", "STRATEGY", "SELF"])
def test_model_self_approval_blocked(kind):
    res = evaluate_gate_transition("NOT_READY", "TECHNICALLY_READY", base_evidence(), request={"actor_kind": kind})
    assert not res["accepted"]
    assert any(r.startswith("MODEL_SELF_APPROVAL_REJECTED") for r in res["reasons"])


def test_missing_actor_blocked_and_evidence_self_approval_blocked():
    assert not evaluate_gate_transition("NOT_READY", "TECHNICALLY_READY", base_evidence(), request={})["accepted"]
    res = evaluate_gate_transition("NOT_READY", "TECHNICALLY_READY", base_evidence(model_self_approved=True), request=REVIEWER)
    assert "MODEL_SELF_APPROVAL_REJECTED:evidence" in res["reasons"]
    res2 = evaluate_gate_transition("NOT_READY", "TECHNICALLY_READY", base_evidence(approved_by_kind="MODEL"), request=REVIEWER)
    assert not res2["accepted"]


def test_raw_hit_rate_90pct_blocked():
    ev = base_evidence(hit_rate=0.90, raw_hit_rate_only=True)
    res = evaluate_gate_transition("STATISTICALLY_SUPPORTED", "ECONOMICALLY_SUPPORTED", ev, request=REVIEWER)
    assert not res["accepted"] and "RAW_HIT_RATE_ONLY_PROMOTION_REJECTED" in res["reasons"]
    res2 = evaluate_gate_transition(
        "STATISTICALLY_SUPPORTED", "ECONOMICALLY_SUPPORTED", base_evidence(hit_rate=0.90),
        request={**REVIEWER, "promotion_basis": "RAW_HIT_RATE"},
    )
    assert not res2["accepted"] and "RAW_HIT_RATE_ONLY_PROMOTION_REJECTED" in res2["reasons"]
    # taxa de acerto alta com EV_LCB_95 <= 0 continua bloqueada
    res3 = evaluate_gate_transition(
        "STATISTICALLY_SUPPORTED", "ECONOMICALLY_SUPPORTED", base_evidence(hit_rate=0.90, ev_lcb_95=-0.1), request=REVIEWER
    )
    assert not res3["accepted"] and "EV_LCB_95_NOT_POSITIVE" in res3["reasons"]


@pytest.mark.parametrize("flag", ["admin_override", "override", "force", "bypass", "config_override", "model_override", "skip_gates"])
def test_admin_or_config_override_blocked(flag):
    res = evaluate_gate_transition("RISK_APPROVED", "HUMAN_APPROVAL_REQUIRED", base_evidence(), request={**REVIEWER, flag: True})
    assert not res["accepted"] and f"BYPASS_FLAG_REJECTED:{flag}" in res["reasons"]
    res2 = evaluate_gate_transition("RISK_APPROVED", "HUMAN_APPROVAL_REQUIRED", base_evidence(**{flag: "true"}), request=REVIEWER)
    assert not res2["accepted"]


@pytest.mark.parametrize(
    "cur,tgt",
    [
        ("NOT_READY", "DATA_VALIDATED"),
        ("NOT_READY", "AUTHORIZED"),
        ("TECHNICALLY_READY", "ECONOMICALLY_SUPPORTED"),
        ("DATA_VALIDATED", "AUTHORIZED"),
        ("RISK_APPROVED", "AUTHORIZED"),
        ("ECONOMICALLY_SUPPORTED", "AUTHORIZED"),
        ("TECHNICALLY_READY", "NOT_READY"),
        ("AUTHORIZED", "AUTHORIZED"),
    ],
)
def test_skipping_or_non_sequential_states_blocked(cur, tgt):
    ev = base_evidence(human_approval=human_approval())
    res = evaluate_gate_transition(cur, tgt, ev, request=REVIEWER)
    assert not res["accepted"] and "NON_SEQUENTIAL_TRANSITION_REJECTED" in res["reasons"]
    assert res["resulting_state"] == cur


@pytest.mark.parametrize("comp", list(COST_COMPONENTS))
def test_unknown_cost_blocks_economic_support(comp):
    costs = dict(KNOWN_COSTS)
    costs[comp] = "UNKNOWN"
    res = evaluate_gate_transition("STATISTICALLY_SUPPORTED", "ECONOMICALLY_SUPPORTED", base_evidence(costs=costs), request=REVIEWER)
    assert not res["accepted"] and f"COST_COMPONENT_UNKNOWN:{comp}" in res["reasons"]
    costs2 = dict(KNOWN_COSTS)
    del costs2[comp]
    res2 = evaluate_gate_transition("STATISTICALLY_SUPPORTED", "ECONOMICALLY_SUPPORTED", base_evidence(costs=costs2), request=REVIEWER)
    assert not res2["accepted"] and f"COST_COMPONENT_MISSING:{comp}" in res2["reasons"]


def test_unknown_is_never_coerced_to_zero():
    cand = {"source_domain": "CRYPTO_FUTURES", "target_domain": "CRYPTO_FUTURES", "data_origin": "REAL", "ev_lcb_95": 2.0,
            "sufficient_sample": True, "out_of_sample": True, "multiple_hypothesis_correction_passed": True,
            "temporal_stability": True, "independent_reproduction": True, "costs_measured": True, "same_application_domain": True,
            "costs": {**KNOWN_COSTS, "slippage": "UNKNOWN", "market_impact": None}}
    res = evaluate_economic_candidate(cand)
    assert res["economically_approved"] is False
    assert set(res["unknown_costs_preserved_as_unknown"]) == {"slippage", "market_impact"}


@pytest.mark.parametrize("over", [{"synthetic": True}, {"data_origin": "SYNTHETIC"}, {"data_origin": "SIMULATED_RANDOM"}])
def test_synthetic_data_blocked(over):
    res = evaluate_gate_transition("TECHNICALLY_READY", "DATA_VALIDATED", base_evidence(**over), request=REVIEWER)
    assert not res["accepted"] and "SYNTHETIC_DATA_REJECTED" in res["reasons"]


def test_missing_data_origin_blocked():
    ev = base_evidence()
    del ev["data_origin"]
    res = evaluate_gate_transition("TECHNICALLY_READY", "DATA_VALIDATED", ev, request=REVIEWER)
    assert "DATA_ORIGIN_MISSING_OR_UNKNOWN" in res["reasons"]


@pytest.mark.parametrize("src,tgt", [("CRYPTO_FUTURES", "XGLOBAL_OTC"), ("XGLOBAL_OTC", "CRYPTO_FUTURES")])
def test_cross_domain_transfer_blocked(src, tgt):
    res = evaluate_gate_transition("TECHNICALLY_READY", "DATA_VALIDATED", base_evidence(source_domain=src, target_domain=tgt), request=REVIEWER)
    assert not res["accepted"]
    assert any(r.startswith("CROSS_DOMAIN_TRANSFER_REJECTED") for r in res["reasons"])


@pytest.mark.parametrize("lcb", [0.0, -0.01, -8.18, "UNKNOWN", None, float("nan"), True])
def test_ev_lcb_not_positive_or_unknown_blocked(lcb):
    res = evaluate_gate_transition("STATISTICALLY_SUPPORTED", "ECONOMICALLY_SUPPORTED", base_evidence(ev_lcb_95=lcb), request=REVIEWER)
    assert not res["accepted"]
    assert any(r.startswith("EV_LCB_95") for r in res["reasons"])


def test_statistical_requires_independent_reviewer():
    ev = base_evidence(reviewed_by_kind="MODEL")
    res = evaluate_gate_transition("DATA_VALIDATED", "STATISTICALLY_SUPPORTED", ev, request=REVIEWER)
    assert "INDEPENDENT_REVIEW_MISSING" in res["reasons"]


# ---------------------------------------------------------------- aprovação humana
def test_authorized_requires_independent_explicit_human_record():
    ok = evaluate_gate_transition("HUMAN_APPROVAL_REQUIRED", "AUTHORIZED", base_evidence(human_approval=human_approval()), request=REVIEWER)
    assert ok["accepted"]
    cases = [
        None,
        human_approval(approver_kind="MODEL"),
        human_approval(approver_kind="ADMIN"),
        human_approval(explicit=False),
        human_approval(approver_id=None),
        human_approval(approval_record_id=""),
        human_approval(scope="OTHER"),
        human_approval(prior_gates_passed=["TECHNICALLY_READY"]),
    ]
    for rec in cases:
        ev = base_evidence()
        if rec is not None:
            ev["human_approval"] = rec
        res = evaluate_gate_transition("HUMAN_APPROVAL_REQUIRED", "AUTHORIZED", ev, request=REVIEWER)
        assert not res["accepted"], rec
        assert res["resulting_state"] == "HUMAN_APPROVAL_REQUIRED"


def test_human_cannot_skip_to_authorized_from_earlier_state():
    res = evaluate_gate_transition("RISK_APPROVED", "AUTHORIZED", base_evidence(human_approval=human_approval()), request={"actor_kind": "INDEPENDENT_HUMAN"})
    assert not res["accepted"]


# ---------------------------------------------------------------- economia
def test_break_even_80pct_payout_is_55_56pct():
    be = theoretical_break_even(0.80)
    assert be == pytest.approx(1 / 1.8)
    assert round(be * 100, 2) == 55.56
    assert ECONOMIC_VALIDATION_CONTRACT["theoretical_break_even_pct"] == 55.56
    assert ECONOMIC_VALIDATION_CONTRACT["minimum_approval_criterion"] == "EV_LCB_95 > 0"
    assert ECONOMIC_VALIDATION_CONTRACT["raw_hit_rate_alone_approves"] is False
    assert ECONOMIC_VALIDATION_CONTRACT["frozen_cycle_reopened"] is False
    for bad in (0, -0.5, float("nan"), True):
        with pytest.raises(ValueError):
            theoretical_break_even(bad)


def test_audited_ae_af_zero_of_five_pass():
    st = audited_front_ae_af_economic_status()
    assert st["total"] == 5
    assert st["ev_lcb_95_positive_count"] == 0
    assert all(v["ev_net_lcb95_bps"] < 0 for v in st["configurations"].values())


def test_economic_candidate_raw_hit_rate_not_considered():
    res = evaluate_economic_candidate({"hit_rate": 0.95})
    assert res["economically_approved"] is False
    assert res["raw_hit_rate_considered_for_approval"] is False


# ---------------------------------------------------------------- inventário
def test_engine_inventory_complete_and_imports_cleanly():
    inv = build_engine_inventory(verify_imports=True)
    on_disk = {p.stem for p in APP_DIR.glob("*.py") if p.stem != "__init__"}
    listed = {e["module"].split("/")[-1][:-3] for e in inv["engines"]}
    assert listed == on_disk
    assert inv["module_count"] == len(on_disk)
    required = {"name", "module", "function", "inputs", "outputs", "dependencies", "data_used", "limitations", "tests", "evidences", "potential_conflicts", "decision_impact"}
    for e in inv["engines"]:
        assert required <= set(e), e["name"]
        assert (APP_DIR.parent.parent / e["module"]).is_file()
        assert e["imports_cleanly"] is True, e
        assert e["predictive_capability_proven"] is False
        for dep in e["dependencies"]:
            assert (APP_DIR.parent.parent / dep).is_file(), dep
        importlib.import_module("app." + e["name"])
    r = next(e for e in inv["engines"] if e["name"] == "front_r_visual_predictive_layer")
    assert r["descriptive_visual_only"] is True and len(r["overlays"]) == 5
    assert inv["overlays_r1_to_r5_descriptive_only"] is True
    assert inv["no_engine_duplicated"] is True


# ---------------------------------------------------------------- paper / risco
def test_paper_and_risk_audit_simulation_only():
    a = audit_paper_trading_and_risk()
    assert a["label"] == "SIMULATION_ONLY — NOT REAL EXECUTION"
    assert a["paper_trading_is_real_execution"] is False
    assert a["all_code_checks_passed"] is True, a["code_checks"]
    reqs = {r["requirement"] for r in a["requirements"]}
    assert reqs == {
        "registro_de_sinais", "timestamp_de_decisao", "snapshot_dos_dados", "preco_de_referencia", "resultado_observado",
        "auditoria_de_divergencias", "registro_de_falhas", "controle_de_risco", "limites_de_exposicao_simulada",
        "kill_switch", "monitoramento", "relatorio_diario", "reconciliacao_de_resultados",
    }
    assert a["real_orders"] == 0 and a["broker_connection"] is False


def test_daily_reconciliation_snapshot_detects_divergence_and_is_read_only():
    day_ms = 1798329600000  # 2026-12-27T00:00:00Z
    trades = [
        {"id": 1, "opened_at_ms": day_ms + 1000, "closed_at_ms": day_ms + 61000, "direction": "UP", "entry_close": 100.0, "exit_close": 101.0, "result": "WIN", "pnl": 0.8, "stake": 1.0},
        {"id": 2, "opened_at_ms": day_ms + 2000, "closed_at_ms": day_ms + 62000, "direction": "DOWN", "entry_close": 100.0, "exit_close": 101.0, "result": "WIN", "pnl": 0.8, "stake": 1.0},
        {"id": 3, "opened_at_ms": day_ms + 3000, "closed_at_ms": day_ms + 63000, "direction": "UP", "entry_close": 100.0, "exit_close": None, "result": "LOSS", "pnl": -1.0, "stake": 1.0},
        {"id": 4, "opened_at_ms": day_ms - 5000, "direction": "UP", "entry_close": 1, "exit_close": 2, "result": "WIN"},
    ]
    original = deepcopy(trades)
    audits = [{"ts_ms": day_ms + 4000, "kind": "auto_skip"}, {"ts_ms": day_ms + 5000, "kind": "info"}]
    snap = build_daily_reconciliation_snapshot(trades, "2026-12-27", audit_events=audits)
    assert trades == original
    assert snap["label"] == SIMULATION_LABEL
    assert snap["trades_in_day"] == 3
    assert snap["divergence_count"] == 1 and snap["divergences"][0]["id"] == 2
    assert snap["divergences"][0]["recomputed"] == "LOSS"
    assert any(m["id"] == 3 for m in snap["missing_data"])
    assert snap["failure_count"] == 1
    assert snap["reconciled"] is False
    assert snap["real_execution"] is False
    assert snap["decision"] == "AGUARDAR"
    again = build_daily_reconciliation_snapshot(trades, "2026-12-27", audit_events=audits)
    assert again["snapshot_sha256"] == snap["snapshot_sha256"]


def test_daily_snapshot_unknown_pnl_preserved():
    day_ms = 1798329600000
    snap = build_daily_reconciliation_snapshot(
        [{"id": 1, "opened_at_ms": day_ms, "closed_at_ms": day_ms + 1, "direction": "UP", "entry_close": 1.0, "exit_close": 2.0, "result": "WIN", "pnl": None}],
        "2026-12-27",
    )
    assert snap["simulated_pnl_total"] == "UNKNOWN"


# ---------------------------------------------------------------- estado atual, central, travas
def test_current_state_is_technically_ready_and_locked():
    cur = compute_current_operational_state()
    assert cur["current_state"] == "TECHNICALLY_READY"
    assert cur["production_validated"] is False
    assert set(cur["blocking_reasons_by_state"]) == set(OPERATIONAL_GATE_STATES[2:])
    assert_locked(cur["operational_output"])


def test_twelve_permanent_locks_preserved():
    expected = {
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
    }
    for k, v in expected.items():
        assert FRONT_AM_PERMANENT_LOCKS[k] == v
        assert FRONT_AA_LOCK_STATE[k] == v
    assert FRONT_AM_PERMANENT_LOCKS["DECISION"] == "AGUARDAR"
    from app import safety
    assert safety.REAL_ORDERS == 0 and safety.LIVE_EXECUTION == "DISABLED"


def test_evidence_center_exposes_front_am_without_breaking_existing_fields():
    payload = build_evidence_center_payload()
    for key in ("center_version", "lock_state", "decision", "visual_overlays_policy", "section_a_general_state",
                "section_b_predictive_evidence", "section_c_data_quality", "section_d_costs", "section_e_aguardar_reasons",
                "evidence_contract", "readiness_matrix", "fronts_registry", "front_ae_selective_accuracy_audit",
                "front_ag_scientific_freeze", "protected_files_integrity"):
        assert key in payload
    am = payload["front_am_operational_gate"]
    assert am["read_only"] is True
    assert am["operational_gate"]["states"] == list(OPERATIONAL_GATE_STATES)
    assert am["operational_gate"]["current"]["current_state"] == "TECHNICALLY_READY"
    assert am["audited_economic_status"]["ev_lcb_95_positive_count"] == 0
    assert am["decision"] == "AGUARDAR"
    assert payload["decision"] == "AGUARDAR"
    assert payload["visual_overlays_policy"]["visual_overlays_descriptive_only"] is True
    assert payload["protected_files_integrity"]["all_present_match"] is True


def test_evidence_center_endpoint_auth_and_front_am():
    from app.main import app
    import os

    pwd = os.environ.get("APP_PASSWORD", "")
    with TestClient(app) as client:
        anon = client.get("/api/evidence-center")
        assert anon.status_code in (401, 403)
        token = base64.b64encode(f"titan:{pwd}".encode()).decode()
        resp = client.get("/api/evidence-center", headers={"Authorization": f"Basic {token}"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["front_am_operational_gate"]["operational_gate"]["current"]["current_state"] == "TECHNICALLY_READY"
        assert body["front_am_operational_gate"]["lock_state"]["REAL_ORDERS"] == 0


def test_record_is_copy_safe():
    rec = build_front_am_evidence_record()
    rec["lock_state"]["REAL_ORDERS"] = 99
    assert build_front_am_evidence_record()["lock_state"]["REAL_ORDERS"] == 0
