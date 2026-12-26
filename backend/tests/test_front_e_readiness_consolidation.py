"""Unit, integration, and CI companion fixture tests for TITAN VISION AI — Front E."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path

from app.front_c_edge_discovery import (
    audit_ohlcv_data_and_microstructure_gaps,
    audit_real_union_losses,
    run_front_c_full_validation,
)
from app.front_d_evidence_infrastructure import (
    OfficialBrokerReceipt,
    ProspectiveValidationLedger,
    TitanSignalRecord,
)
from app.front_e_readiness_consolidation import (
    CI_SKIPPED_LOCAL_ARTIFACT_TESTS,
    HOLDOUT,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE,
    OPERATIONAL_DECISION,
    REAL_ORDERS,
    SYNTHETIC_DATA,
    ReceiptProvenance,
    evaluate_prospective_entry_criteria,
    export_ledger_jsonl,
    guardrails_snapshot,
    load_and_verify_ledger_jsonl,
    reconcile_with_verifiable_provenance,
    run_consolidated_fronts_b_c_d_audit,
    run_front_e_consolidation_audit,
    verify_strict_anti_lookahead,
)
from app.prospective_validation_protocol import DEV_CUTOFF_MS
from app.research_reopening_gate import evaluate_from_reconciliation_report
from app.settlement_verification import SettlementReconciler

VALID_SHA_A = hashlib.sha256(b"official-xglobal-receipt-payload").hexdigest()
VALID_SHA_B = hashlib.sha256(b"official-xglobal-export-file").hexdigest()


def _make_signal_receipt_prov(
    idx: int,
    *,
    origin_label: str = "OFFICIAL_BROKER_EXPORT",
    official_channel: str = "XGLOBAL_OFFICIAL_STATEMENT_EXPORT",
    receipt_sha256: str = VALID_SHA_A,
    source_file_sha256: str = VALID_SHA_B,
    is_simulated: bool = False,
) -> tuple[TitanSignalRecord, OfficialBrokerReceipt, ReceiptProvenance]:
    base_ts = 1_767_225_600_000 + idx * 300_000
    sig_id = f"SIG-E-{idx:03d}"
    op_id = f"XG-OP-E-{idx:05d}"
    sig = TitanSignalRecord(
        signal_id=sig_id,
        original_timestamp_ms=base_ts,
        symbol="EURUSD.OTC",
        timeframe="M5",
        predicted_direction="CALL",
        entry_timestamp_ms=base_ts + 1_000,
        expected_expiry_ms=base_ts + 301_000,
        local_entry_price=1.1000,
        local_exit_price=1.1012,
        local_result="WIN",
    )
    rec = OfficialBrokerReceipt(
        broker_operation_id=op_id,
        signal_id=sig_id,
        symbol="EURUSD.OTC",
        timeframe="M5",
        direction="CALL",
        entry_timestamp_ms=base_ts + 1_200,
        open_price=1.1000,
        expiry_timestamp_ms=base_ts + 301_200,
        official_settlement_price=1.1012,
        official_result="WIN",
        payout=0.80,
        costs=0.0,
        origin="OFFICIAL_BROKER_EXPORT",
    )
    prov = ReceiptProvenance(
        broker_operation_id=op_id,
        official_channel=official_channel,
        origin_label=origin_label,
        receipt_sha256=receipt_sha256,
        source_file_sha256=source_file_sha256,
        captured_at_ms=base_ts + 310_000,
        is_simulated=is_simulated,
    )
    return sig, rec, prov


def test_front_e_guardrails_and_consolidated_audit() -> None:
    snap = guardrails_snapshot()
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert HOLDOUT == "FROZEN_AND_UNTOUCHED"
    assert LIVE_COLLECTION_ENABLED is False
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert OPERATIONAL_DECISION == "AGUARDAR"
    assert snap["OPERATIONAL_DECISION"] == "AGUARDAR"

    audit = run_consolidated_fronts_b_c_d_audit()
    assert audit["guardrails_aligned"] is True
    assert audit["minimal_frozen_baseline_passed"] is True
    assert audit["xglobal_progress"] == "0/8"
    assert audit["cross_contract_taxonomy"]["evidence_protocol_count"] == 8
    assert audit["cross_contract_taxonomy"]["front_d_requirements_count"] == 8
    assert audit["cross_contract_taxonomy"]["cross_map_complete"] is True
    assert audit["ci_skipped_local_tests_count"] == 8
    assert len(CI_SKIPPED_LOCAL_ARTIFACT_TESTS) == 8
    assert audit["operational_decision"] == "AGUARDAR"


def test_provenance_hardened_reconciliation_accepts_30_valid_and_rejects_bad_provenance() -> None:
    signals = []
    receipts = []
    provs = {}
    for i in range(30):
        s, r, p = _make_signal_receipt_prov(i)
        signals.append(s)
        receipts.append(r)
        provs[r.broker_operation_id] = p

    ok = reconcile_with_verifiable_provenance(
        signals=signals, receipts=receipts, provenances=provs
    )
    assert ok["provenance_verified_count"] == 30
    assert ok["provenance_rejected_count"] == 0
    assert ok["hardened_readiness_gate_passed"] is True
    assert ok["progress_label"] == "30/30"
    assert ok["operational_decision"] == "AGUARDAR"

    # Reject missing SHA-256, simulated flag, and UNIT_TEST_FIXTURE_ONLY origin
    bad_provs = dict(provs)
    _, r0, _ = _make_signal_receipt_prov(0)
    bad_provs[r0.broker_operation_id] = ReceiptProvenance(
        broker_operation_id=r0.broker_operation_id,
        official_channel="XGLOBAL_OFFICIAL_STATEMENT_EXPORT",
        origin_label="UNIT_TEST_FIXTURE_ONLY",
        receipt_sha256="not-a-sha",
        source_file_sha256=VALID_SHA_B,
        captured_at_ms=1_767_225_900_000,
        is_simulated=True,
    )
    rejected = reconcile_with_verifiable_provenance(
        signals=signals, receipts=receipts, provenances=bad_provs
    )
    assert rejected["hardened_readiness_gate_passed"] is False
    assert rejected["readiness_status"] == "BLOCKED_AGUARDAR"
    assert rejected["provenance_rejected_count"] == 1
    reasons = rejected["provenance_anomalies"][0]["reasons"]
    assert "SIMULATED_OR_DEMO_PROVENANCE_FORBIDDEN" in reasons
    assert "INVALID_RECEIPT_SHA256" in reasons


def test_prospective_ledger_jsonl_export_reload_tamper_and_anti_lookahead() -> None:
    ledger = ProspectiveValidationLedger(dev_cutoff_ms=DEV_CUTOFF_MS)
    t0 = DEV_CUTOFF_MS + 60_000
    ledger.append_prediction(
        signal_id="PROSP-001",
        timestamp_ms=t0,
        symbol="EURUSD.OTC",
        timeframe="M5",
        direction="CALL",
        calibrated_prob=0.58,
        prob_lcb_95=0.56,
        regime="NORMAL",
    )
    ledger.append_abstention(
        timestamp_ms=t0 + 60_000,
        symbol="EURUSD.OTC",
        timeframe="M5",
        reason="EV_LCB_95_NEGATIVE",
        regime="NORMAL",
    )
    ledger.append_official_outcome(
        signal_id="PROSP-001",
        broker_operation_id="XG-PROSP-0001",
        timestamp_ms=t0 + 300_000,
        symbol="EURUSD.OTC",
        timeframe="M5",
        official_result="WIN",
        payout=0.80,
        costs=0.0,
    )

    exported = export_ledger_jsonl(ledger)
    loaded = load_and_verify_ledger_jsonl(exported, dev_cutoff_ms=DEV_CUTOFF_MS)
    assert loaded["valid"] is True
    assert loaded["entry_count"] == 3
    assert loaded["errors"] == []

    anti = verify_strict_anti_lookahead(loaded["entries"], dev_cutoff_ms=DEV_CUTOFF_MS)
    assert anti["anti_lookahead_passed"] is True
    assert anti["matched_predictions"] == 1

    # Tamper payload and verify SHA-256 detection
    tampered = exported.replace('"WIN"', '"LOSS"')
    tampered_res = load_and_verify_ledger_jsonl(tampered, dev_cutoff_ms=DEV_CUTOFF_MS)
    assert tampered_res["valid"] is False
    assert any("ENTRY_HASH_TAMPERED" in err for err in tampered_res["errors"])


def test_prospective_entry_criteria_blocked_current_and_passes_when_all_met() -> None:
    current = evaluate_prospective_entry_criteria(
        xglobal_verified_docs=0,
        reconciled_receipts_with_provenance=0,
        neon_staging_validated=False,
        microstructure_scope_qualified=False,
    )
    assert current["can_start_prospective_validation"] is False
    assert current["status"] == "BLOCKED_AGUARDAR"
    assert current["passed_count"] == 2
    assert current["total_criteria"] == 6
    assert current["operational_decision"] == "AGUARDAR"

    ready = evaluate_prospective_entry_criteria(
        xglobal_verified_docs=8,
        reconciled_receipts_with_provenance=30,
        neon_staging_validated=True,
        microstructure_scope_qualified=True,
    )
    assert ready["can_start_prospective_validation"] is True
    assert ready["status"] == "READY_TO_START_PROSPECTIVE_VALIDATION"
    assert ready["passed_count"] == 6
    assert ready["operational_decision"] == "AGUARDAR"


def test_full_front_e_consolidation_audit_runner() -> None:
    res = run_front_e_consolidation_audit()
    assert res["front"] == "FRONT_E_READINESS_CONSOLIDATION"
    assert res["operational_decision"] == "AGUARDAR"
    assert res["neon_staging_offline_status"]["all_offline_checks_passed"] is True
    assert res["neon_staging_offline_status"]["staging_validated"] is False
    assert res["neon_staging_offline_status"]["live_neon_connected"] is False
    assert res["prospective_entry_criteria"]["can_start_prospective_validation"] is False


# ---------------------------------------------------------------------------
# Companion Reproducible CI Fixture Tests for the 8 Local-Artifact Tests
# EXPLICITLY LABELED: SYNTHETIC_UNIT_TEST_FIXTURE_NOT_REAL_EVIDENCE
# (Preserves all 8 real-artifact tests untouched while ensuring remote CI
# exercises the same code paths without depending on local workspace files.)
# ---------------------------------------------------------------------------


def test_ci_companion_fixture_union_obs_reopening_and_loss_audit(tmp_path: Path) -> None:
    """SYNTHETIC_UNIT_TEST_FIXTURE_NOT_REAL_EVIDENCE: exercises union_obs pipelines on remote CI."""
    fixture_obs = [
        {
            "id": f"SYNTHETIC_UNIT_TEST_FIXTURE_NOT_REAL_EVIDENCE_{i}",
            "symbol": "EURUSD.OTC",
            "timeframe": "5m" if i % 2 == 0 else "1m",
            "direction": "CALL" if i % 2 == 0 else "PUT",
            "result": "LOSS" if i < 6 else "WIN",
            "outcome": "LOSS" if i < 6 else "WIN",
            "entry_ts_ms": 1_766_000_000_000 + i * 300_000,
            "expiry_ts_ms": 1_766_000_300_000 + i * 300_000,
            "entry_price": 1.1000,
            "exit_price": 1.0995 if i < 6 else 1.1008,
            "veto_reason": "VETOED_META",
            "cert_expectancy": -0.10,
            "fixture_tag": "SYNTHETIC_UNIT_TEST_FIXTURE_NOT_REAL_EVIDENCE",
        }
        for i in range(10)
    ]
    fixture_path = tmp_path / "synthetic_union_obs_fixture.json"
    fixture_path.write_text(json.dumps(fixture_obs), encoding="utf-8")

    # 1. Exercises Front C audit_real_union_losses code path
    loss_audit = audit_real_union_losses(fixture_path)
    assert loss_audit["available"] is True
    assert loss_audit["total_observations"] == 10
    assert loss_audit["total_real_losses"] == 6

    # 2. Exercises SettlementReconciler + ReopeningGate code path (always blocked AGUARDAR)
    report = SettlementReconciler().reconcile(fixture_obs, receipts=[])
    gate = evaluate_from_reconciliation_report(
        report,
        source_name="SYNTHETIC_UNIT_TEST_FIXTURE_NOT_REAL_EVIDENCE",
        provenance_sha256_valid=True,
        holdout_frozen_intact=True,
        synthetic_data_present=True,
    )
    assert gate["decision"] == "AGUARDAR"
    assert gate["can_reopen_directional_research"] is False
    assert gate["real_orders"] == 0


def test_ci_companion_fixture_front_c_ohlcv_archive_pipeline(tmp_path: Path) -> None:
    """SYNTHETIC_UNIT_TEST_FIXTURE_NOT_REAL_EVIDENCE: exercises Front C archive pipeline on remote CI."""
    archive_dir = tmp_path / "synthetic_m1_archive"
    archive_dir.mkdir()
    csv_path = archive_dir / "EURUSD.OTC.csv"

    # Generate 2,400 deterministic 1-minute bars (40 hours -> 160 M15 bars, 480 M5 bars)
    base_ts = 1_760_000_000_000
    price = 1.1000
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["t", "o", "h", "l", "c", "v"])
        for i in range(2_400):
            delta = 0.0004 * math.sin(i * 0.37) + 0.0002 * math.cos(i * 0.91)
            o = price
            c = max(0.5, o + delta)
            h = max(o, c) + 0.0003
            low = min(o, c) - 0.0003
            v = 100.0 + (i % 17) * 5.0
            writer.writerow([base_ts + i * 60_000, f"{o:.6f}", f"{h:.6f}", f"{low:.6f}", f"{c:.6f}", f"{v:.1f}"])
            price = c

    union_path = tmp_path / "empty_union_fixture.json"
    union_path.write_text("[]", encoding="utf-8")

    gap_audit = audit_ohlcv_data_and_microstructure_gaps(archive_dir)
    assert gap_audit["n_assets"] == 1
    assert gap_audit["missing_microstructure_fields"]["bid_ask_quotes"] == "MISSING_REQUIRES_LEGITIMATE_SOURCE"

    smoke = run_front_c_full_validation(
        archive_dir,
        union_path,
        timeframes=("M1", "M5"),
        n_folds=2,
        n_boot=20,
        max_assets=1,
    )
    assert smoke["operational_decision"] == "AGUARDAR"
    assert smoke["guardrails"]["REAL_ORDERS"] == 0
    assert smoke["guardrails"]["LIVE_COLLECTION_ENABLED"] is False
    for tf in ("M1", "M5"):
        assert smoke["timeframes"][tf]["anti_leakage_all_passed"] is True
