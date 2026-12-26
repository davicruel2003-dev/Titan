"""Testes deterministicos dos Ciclos 91-100 — Congelamento do Baseline e Gate de Reabertura.

Cobre:
- Todos os cenarios de bloqueio do gate de reabertura (BLOCKED_AGUARDAR).
- Avaliacao do baseline atual do TITAN (XGlobal sem documentacao, 0% conciliado -> BLOCKED_AGUARDAR).
- Cenario teorico de aprovacao offline (ELIGIBLE_FOR_OFFLINE_RESEARCH_ONLY, ainda REAL_ORDERS=0).
- Perfil experimental offline simplificado (skip default de REMOVE_FROM_EXPERIMENTAL_PATH, opt-in reversivel).
- Invariante anti-leakage (max_diff == 0.0) e fail-closed AGUARDAR.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.architecture_registry import (
    PIPELINE_MODULE_CLASSIFICATION,
    extract_minimal_causal_features,
    resolve_offline_experimental_modules,
    run_simplified_offline_profile,
)
from app.regime_intelligence import BayesianOnlineChangePointDetector
from app.research_reopening_gate import (
    HOLDOUT_STATUS,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE,
    REAL_ORDERS,
    STATUS_BLOCKED_AGUARDAR,
    STATUS_ELIGIBLE_OFFLINE_ONLY,
    SYNTHETIC_DATA,
    ReopeningGateInput,
    evaluate_from_reconciliation_report,
    evaluate_reopening_gate,
)
from app.settlement_verification import SettlementReconciler


def _valid_offline_input(**overrides) -> ReopeningGateInput:
    base = {
        "source_name": "AUDITED_BROKER_EXPORT_V1",
        "official_broker_docs_verified": True,
        "alternative_source_audited": False,
        "audited_alternative_source_ref": None,
        "reconciled_receipt_count": 45,
        "total_evaluated_records": 50,
        "conflict_receipt_count": 0,
        "provenance_sha256_valid": True,
        "holdout_frozen_intact": True,
        "synthetic_data_present": False,
        "min_reconciled_rate": 0.50,
        "max_conflict_rate": 0.0,
    }
    base.update(overrides)
    return ReopeningGateInput(**base)


def test_guardrail_constants_are_hard_locked() -> None:
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert LIVE_COLLECTION_ENABLED is False
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"


def test_reopening_gate_blocks_missing_documentation_and_audited_source() -> None:
    res = evaluate_reopening_gate(
        _valid_offline_input(
            official_broker_docs_verified=False,
            alternative_source_audited=False,
            audited_alternative_source_ref=None,
        )
    )
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert res["decision"] == "AGUARDAR"
    assert res["can_reopen_directional_research"] is False
    assert "OFFICIAL_DOCUMENTATION_OR_AUDITED_SOURCE_MISSING" in res["blocking_reasons"]
    assert res["real_orders"] == 0
    assert res["live_execution_authorized"] is False


def test_reopening_gate_blocks_zero_reconciled_receipts() -> None:
    res = evaluate_reopening_gate(
        _valid_offline_input(
            reconciled_receipt_count=0,
            total_evaluated_records=51,
            min_reconciled_rate=0.0,
        )
    )
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert res["can_reopen_directional_research"] is False
    assert "RECONCILED_RECEIPT_RATE_BELOW_THRESHOLD" in res["blocking_reasons"]


def test_reopening_gate_blocks_reconciled_rate_below_explicit_threshold() -> None:
    res = evaluate_reopening_gate(
        _valid_offline_input(
            reconciled_receipt_count=10,
            total_evaluated_records=50,
            min_reconciled_rate=0.50,
        )
    )
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert "RECONCILED_RECEIPT_RATE_BELOW_THRESHOLD" in res["blocking_reasons"]


def test_reopening_gate_blocks_settlement_conflict_rate_exceeded() -> None:
    res = evaluate_reopening_gate(
        _valid_offline_input(
            conflict_receipt_count=2,
            total_evaluated_records=50,
            max_conflict_rate=0.01,
        )
    )
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert "SETTLEMENT_CONFLICT_RATE_EXCEEDED" in res["blocking_reasons"]


def test_reopening_gate_blocks_invalid_sha256_provenance() -> None:
    res = evaluate_reopening_gate(_valid_offline_input(provenance_sha256_valid=False))
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert "PROVENANCE_SHA256_INVALID" in res["blocking_reasons"]


def test_reopening_gate_blocks_compromised_holdout() -> None:
    res = evaluate_reopening_gate(_valid_offline_input(holdout_frozen_intact=False))
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert "HOLDOUT_INTEGRITY_COMPROMISED" in res["blocking_reasons"]


def test_reopening_gate_blocks_synthetic_data() -> None:
    res = evaluate_reopening_gate(_valid_offline_input(synthetic_data_present=True))
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert "SYNTHETIC_DATA_PROHIBITED" in res["blocking_reasons"]


@pytest.mark.parametrize(
    "bad_overrides",
    [
        {"source_name": "   "},
        {"reconciled_receipt_count": -1},
        {"total_evaluated_records": 0, "reconciled_receipt_count": 0},
        {"reconciled_receipt_count": 60, "total_evaluated_records": 50},
        {"min_reconciled_rate": math.nan},
        {"max_conflict_rate": 1.5},
    ],
)
def test_reopening_gate_blocks_invalid_or_nan_inputs(bad_overrides: dict) -> None:
    res = evaluate_reopening_gate(_valid_offline_input(**bad_overrides))
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert res["can_reopen_directional_research"] is False
    assert res["real_orders"] == 0


def test_reopening_gate_blocks_current_titan_baseline_via_reconciler() -> None:
    reconciler = SettlementReconciler()
    internal_records = [
        {
            "id": "obs_1",
            "symbol": "EURUSD.OTC",
            "direction": "COMPRA",
            "entry_close": 1.0850,
            "exit_close": 1.0855,
            "result": "WIN",
            "decided_at_ms": 1797000000000,
        },
        {
            "id": "obs_2",
            "symbol": "GBPUSD.OTC",
            "direction": "VENDA",
            "entry_close": 1.2650,
            "exit_close": 1.2655,
            "result": "LOSS",
            "decided_at_ms": 1797000060000,
        },
    ]
    recon = reconciler.reconcile(internal_records, receipts=[])
    res = evaluate_from_reconciliation_report(recon)
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert res["decision"] == "AGUARDAR"
    assert res["can_reopen_directional_research"] is False
    assert "OFFICIAL_DOCUMENTATION_OR_AUDITED_SOURCE_MISSING" in res["blocking_reasons"]
    assert "RECONCILED_RECEIPT_RATE_BELOW_THRESHOLD" in res["blocking_reasons"]
    assert res["metrics"]["reconciled_rate"] == 0.0
    assert res["real_orders"] == 0
    assert res["live_execution_authorized"] is False
    assert len(res["audit_sha256"]) == 64


def test_reopening_gate_theoretical_offline_pass_still_forbids_live_orders() -> None:
    res = evaluate_reopening_gate(_valid_offline_input())
    assert res["status"] == STATUS_ELIGIBLE_OFFLINE_ONLY
    assert res["can_reopen_directional_research"] is True
    assert res["blocking_reasons"] == []
    assert all(res["checks"].values())
    assert res["live_execution_authorized"] is False
    assert res["real_orders"] == 0
    assert res["guardrails"]["LIVE_EXECUTION"] == "DISABLED"
    assert res["guardrails"]["LIVE_COLLECTION_ENABLED"] is False

    res_alt = evaluate_reopening_gate(
        _valid_offline_input(
            official_broker_docs_verified=False,
            alternative_source_audited=True,
            audited_alternative_source_ref="EXCHANGE_OFFICIAL_TICK_AUDIT_2026_Q4",
        )
    )
    assert res_alt["status"] == STATUS_ELIGIBLE_OFFLINE_ONLY
    assert res_alt["can_reopen_directional_research"] is True
    assert res_alt["live_execution_authorized"] is False
    assert res_alt["real_orders"] == 0


def test_reopening_gate_audit_sha256_is_deterministic() -> None:
    inp = _valid_offline_input(reconciled_receipt_count=0)
    r1 = evaluate_reopening_gate(inp)
    r2 = evaluate_reopening_gate(inp)
    assert r1["audit_sha256"] == r2["audit_sha256"]


def test_simplified_offline_profile_skips_removed_modules_by_default_and_is_reversible() -> None:
    default_res = resolve_offline_experimental_modules()
    removed_names = {
        name
        for name, meta in PIPELINE_MODULE_CLASSIFICATION.items()
        if meta["classification"] == "REMOVE_FROM_EXPERIMENTAL_PATH"
    }
    assert len(removed_names) == 4
    assert default_res["profile"] == "SIMPLIFIED_DEFAULT"
    assert default_res["reversible"] is True
    assert default_res["historical_files_deleted"] is False
    assert removed_names.isdisjoint(set(default_res["active_modules"]))
    assert removed_names.issubset(set(default_res["skipped_modules"]))

    opt_in_res = resolve_offline_experimental_modules(include_removed=True)
    assert opt_in_res["profile"] == "CUSTOM_OPT_IN"
    assert removed_names.issubset(set(opt_in_res["active_modules"]))


def test_simplified_offline_profile_fail_closed_and_anti_leakage() -> None:
    rng = np.random.default_rng(91100)
    n = 600
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.2, size=n))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + np.abs(rng.normal(0.0, 0.05, size=n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0.0, 0.05, size=n))

    out = run_simplified_offline_profile(
        open_,
        high,
        low,
        close,
        include_removed=False,
        settlement_verified=False,
        prob_up_calibrated=0.51,
        ev_lcb=-0.08,
    )
    assert out["profile"] == "SIMPLIFIED_DEFAULT"
    assert out["real_orders"] == 0
    assert out["live_execution"] == "DISABLED"
    assert out["decision_payload"]["decision"] == "AGUARDAR"
    assert out["decision_payload"]["abstain"] is True
    assert "BROKER_RECEIPT_MISSING" in out["decision_payload"]["reasons"]

    cut = 400
    f_orig = extract_minimal_causal_features(open_, high, low, close)
    o_p, h_p, l_p, c_p = open_.copy(), high.copy(), low.copy(), close.copy()
    o_p[cut:] *= 1.25
    h_p[cut:] *= 1.25
    l_p[cut:] *= 1.25
    c_p[cut:] *= 1.25
    f_pert = extract_minimal_causal_features(o_p, h_p, l_p, c_p)
    assert float(np.max(np.abs(f_orig[:cut] - f_pert[:cut]))) == 0.0

    b_orig = BayesianOnlineChangePointDetector().evaluate_series(f_orig[:, 0])["change_point_prob"]
    b_pert = BayesianOnlineChangePointDetector().evaluate_series(f_pert[:, 0])["change_point_prob"]
    assert float(np.max(np.abs(b_orig[:cut] - b_pert[:cut]))) == 0.0
