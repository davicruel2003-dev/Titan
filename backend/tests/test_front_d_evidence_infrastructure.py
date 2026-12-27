"""Unit and integration tests for TITAN VISION AI — Front D Evidence & Prospective Infrastructure."""

from __future__ import annotations

import hashlib
import json

import pytest

from app.front_c_edge_discovery import MicrostructureFeedContract, TickQuoteRecord
from app.front_d_evidence_infrastructure import (
    DEV_CUTOFF_MS,
    HOLDOUT,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE,
    OPERATIONAL_DECISION,
    REAL_ORDERS,
    SYNTHETIC_DATA,
    DataProvenance,
    DepthLevel,
    MicrostructureBatch,
    OfficialBrokerReceipt,
    OrderBookSnapshot,
    ProspectiveValidationLedger,
    ReferenceMarketQuote,
    TitanSignalRecord,
    build_complementary_technical_request_pt_en,
    build_xglobal_technical_matrix,
    evaluate_prospective_readiness,
    evaluate_receipt_rejection_criteria,
    reconcile_signals_and_receipts,
    run_front_d_infrastructure_audit,
    run_offline_neon_staging_harness,
    validate_microstructure_infrastructure_batch,
)


def _valid_signal(idx: int = 1) -> TitanSignalRecord:
    base_ts = DEV_CUTOFF_MS + 60_000 * idx
    return TitanSignalRecord(
        signal_id=f"SIG-{idx:04d}",
        original_timestamp_ms=base_ts - 500,
        symbol="BTCUSDT.OTC",
        timeframe="M5",
        predicted_direction="CALL",
        entry_timestamp_ms=base_ts,
        expected_expiry_ms=base_ts + 300_000,
        local_entry_price=100.0,
        local_exit_price=101.0,
        local_result="WIN",
    )


def _valid_receipt(idx: int = 1) -> OfficialBrokerReceipt:
    base_ts = DEV_CUTOFF_MS + 60_000 * idx
    return OfficialBrokerReceipt(
        broker_operation_id=f"XG-OP-{idx:06d}",
        signal_id=f"SIG-{idx:04d}",
        symbol="BTCUSDT.OTC",
        timeframe="M5",
        direction="CALL",
        entry_timestamp_ms=base_ts + 100,
        open_price=100.02,
        expiry_timestamp_ms=base_ts + 300_100,
        official_settlement_price=101.01,
        official_result="WIN",
        payout=0.80,
        costs=0.0,
        origin="OFFICIAL_BROKER_EXPORT",
    )


def _valid_ticks(n: int = 10) -> tuple[TickQuoteRecord, ...]:
    t0 = DEV_CUTOFF_MS + 10_000
    return tuple(
        TickQuoteRecord(
            symbol="BTCUSDT.OTC",
            timestamp_ms=t0 + i * 500,
            bid=100.00 + i * 0.01,
            ask=100.02 + i * 0.01,
            mid=100.01 + i * 0.01,
            volume=5.0,
            receive_timestamp_ms=t0 + i * 500 + 25,
            source_name="LICENSED_TICK_ARCHIVE",
            is_synthetic=False,
            market_type="OTC",
            sequence_id=i + 1,
        )
        for i in range(n)
    )


# ---------------------------------------------------------------------------
# 1. XGlobal 8-Requirement Matrix & Complementary Technical Request
# ---------------------------------------------------------------------------


def test_xglobal_matrix_reports_0_of_8_and_zero_invented_endpoints() -> None:
    matrix = build_xglobal_technical_matrix()
    assert matrix["total_requirements"] == 8
    assert matrix["verified_count"] == 0
    assert matrix["missing_count"] == 8
    assert matrix["progress_label"] == "0/8"
    assert matrix["invented_endpoints_count"] == 0
    assert matrix["live_broker_connection_enabled"] is False
    assert matrix["status"] == "BLOCKED_AGUARDAR"
    assert matrix["operational_decision"] == "AGUARDAR"
    assert len(matrix["receipt_rejection_criteria"]) >= 8

    req = build_complementary_technical_request_pt_en()
    assert req["auto_send_enabled"] is False
    assert req["requires_human_dispatch"] is True
    assert req["invented_endpoints_count"] == 0
    assert req["requirements_covered"] == 8
    assert "broker_operation_id" in req["pt"]
    assert "broker_operation_id" in req["en"]


# ---------------------------------------------------------------------------
# 2. Auditable 1:1 Operation Reconciliation Engine (All Failure Modes)
# ---------------------------------------------------------------------------


def test_reconciliation_clean_1to1_and_30_receipt_gate() -> None:
    # 1 clean pair -> reconciled 1/30 -> still BLOCKED_AGUARDAR
    r1 = reconcile_signals_and_receipts([_valid_signal(1)], [_valid_receipt(1)])
    assert r1["reconciled_count"] == 1
    assert r1["anomaly_count"] == 0
    assert r1["readiness_gate_passed"] is False
    assert r1["readiness_status"] == "BLOCKED_AGUARDAR"

    # 30 clean 1:1 pairs -> passes 30-receipt readiness gate
    sigs = [_valid_signal(i) for i in range(1, 31)]
    rcpts = [_valid_receipt(i) for i in range(1, 31)]
    r30 = reconcile_signals_and_receipts(sigs, rcpts)
    assert r30["reconciled_count"] == 30
    assert r30["rejected_count"] == 0
    assert r30["anomaly_count"] == 0
    assert r30["readiness_gate_passed"] is True
    assert r30["progress_label"] == "30/30"


def test_reconciliation_detects_all_required_failure_modes() -> None:
    sig1 = _valid_signal(1)
    rcpt1 = _valid_receipt(1)

    # (a) Duplicate broker_operation_id and duplicate signal_id
    dup_sig = reconcile_signals_and_receipts([sig1, sig1], [rcpt1])
    assert "DUPLICATE_SIGNAL_ID" in dup_sig["anomaly_counts"]
    assert dup_sig["reconciled_count"] == 0

    sig2 = _valid_signal(2)
    rcpt2_dup_op = OfficialBrokerReceipt(
        **{**rcpt1.__dict__, "signal_id": sig2.signal_id}
    )
    dup_op = reconcile_signals_and_receipts([sig1, sig2], [rcpt1, rcpt2_dup_op])
    assert "DUPLICATE_BROKER_OPERATION_ID" in dup_op["anomaly_counts"]
    assert dup_op["reconciled_count"] == 0

    # (b) Missing records (unmatched signal & unmatched receipt)
    missing = reconcile_signals_and_receipts([sig1], [_valid_receipt(99)])
    assert "MISSING_RECEIPT_FOR_SIGNAL" in missing["anomaly_counts"]
    assert "MISSING_SIGNAL_FOR_RECEIPT" in missing["anomaly_counts"]
    assert missing["reconciled_count"] == 0

    # (c) Temporal divergence (entry & expiry beyond tolerance)
    temp_rcpt = OfficialBrokerReceipt(
        **{
            **rcpt1.__dict__,
            "entry_timestamp_ms": sig1.entry_timestamp_ms + 30_000,
            "expiry_timestamp_ms": sig1.expected_expiry_ms + 30_000,
        }
    )
    temp_res = reconcile_signals_and_receipts([sig1], [temp_rcpt])
    assert "TEMPORAL_DIVERGENCE_ENTRY" in temp_res["anomaly_counts"]
    assert "TEMPORAL_DIVERGENCE_EXPIRY" in temp_res["anomaly_counts"]

    # (d) Divergent result (local WIN vs official LOSS)
    div_rcpt = OfficialBrokerReceipt(
        **{
            **rcpt1.__dict__,
            "official_settlement_price": 99.0,
            "official_result": "LOSS",
        }
    )
    div_res = reconcile_signals_and_receipts([sig1], [div_rcpt])
    assert "RESULT_DIVERGENT_FROM_LOCAL" in div_res["anomaly_counts"]

    # (e) Inconsistent prices (non-positive & big price divergence & result mismatch with prices)
    bad_price_rcpt = OfficialBrokerReceipt(
        **{
            **rcpt1.__dict__,
            "open_price": 115.0,
            "official_settlement_price": 110.0,
            "official_result": "WIN",  # CALL with 110 < 115 is inconsistent!
        }
    )
    price_res = reconcile_signals_and_receipts([sig1], [bad_price_rcpt])
    assert "OPEN_PRICE_DIVERGENCE" in price_res["anomaly_counts"]
    assert "OFFICIAL_RESULT_INCONSISTENT_WITH_PRICES" in price_res["anomaly_counts"]

    # (f) Receipt without official broker_operation_id & demo/synthetic origin
    no_id_demo = OfficialBrokerReceipt(
        **{**rcpt1.__dict__, "broker_operation_id": "   ", "origin": "DEMO_ACCOUNT"}
    )
    reasons = evaluate_receipt_rejection_criteria(no_id_demo)
    assert "MISSING_BROKER_OPERATION_ID" in reasons
    assert "SYNTHETIC_OR_DEMO_ORIGIN_FORBIDDEN" in reasons

    # (g) Wrong correspondence between signal and operation (wrong symbol/direction/tf)
    wrong_corr = OfficialBrokerReceipt(
        **{**rcpt1.__dict__, "symbol": "EURUSD.OTC", "direction": "PUT"}
    )
    corr_res = reconcile_signals_and_receipts([sig1], [wrong_corr])
    assert "WRONG_SIGNAL_OPERATION_CORRESPONDENCE" in corr_res["anomaly_counts"]


# ---------------------------------------------------------------------------
# 3. Microstructure Infrastructure (Composing Front C)
# ---------------------------------------------------------------------------


def test_microstructure_infrastructure_validation_pass_and_fail_closed() -> None:
    sha = hashlib.sha256(b"legitimate-tick-archive-v1").hexdigest()
    t0 = DEV_CUTOFF_MS + 10_000
    prov = DataProvenance(
        source_provider="LICENSED_TICK_ARCHIVE",
        license_verified=True,
        data_origin="LEGITIMATE_MARKET_FEED",
        sha256_manifest=sha,
        captured_at_ms=t0,
    )
    ob = OrderBookSnapshot(
        symbol="BTCUSDT.OTC",
        origin_timestamp_ms=t0,
        receive_timestamp_ms=t0 + 20,
        bids=(DepthLevel(100.00, 10.0), DepthLevel(99.99, 15.0)),
        asks=(DepthLevel(100.02, 12.0), DepthLevel(100.04, 20.0)),
    )
    ref = ReferenceMarketQuote(
        otc_symbol="BTCUSDT.OTC",
        conventional_symbol="BTCUSDT",
        origin_timestamp_ms=t0,
        receive_timestamp_ms=t0 + 15,
        otc_mid=100.01,
        conventional_mid=100.00,
        conventional_source="BINANCE_SPOT_ARCHIVE",
        is_settlement_substitute=False,
    )
    batch = MicrostructureBatch(
        provenance=prov,
        ticks=_valid_ticks(10),
        order_books=(ob,),
        reference_quotes=(ref,),
    )
    contract = MicrostructureFeedContract(min_required_ticks=5)
    ok = validate_microstructure_infrastructure_batch(batch, feed_contract=contract)
    assert ok["valid"] is True
    assert ok["live_collection_enabled"] is False
    assert ok["mean_otc_vs_conventional_basis_bps"] == pytest.approx(1.0, abs=1e-3)

    # Live collection must raise ValueError
    with pytest.raises(ValueError):
        MicrostructureBatch(
            provenance=prov,
            ticks=_valid_ticks(5),
            live_collection_enabled=True,
        )

    # Fail-closed: synthetic provenance, inverted order book, negative latency, settlement substitute
    bad_prov = DataProvenance(
        source_provider="SYNTH",
        license_verified=False,
        data_origin="SYNTHETIC_GENERATOR",
        sha256_manifest="not-a-sha",
        captured_at_ms=0,
    )
    inverted_ob = OrderBookSnapshot(
        symbol="BTCUSDT.OTC",
        origin_timestamp_ms=t0,
        receive_timestamp_ms=t0 - 10,  # negative latency
        bids=(DepthLevel(100.05, 10.0),),
        asks=(DepthLevel(100.01, 10.0),),  # ask < bid
    )
    bad_ref = ReferenceMarketQuote(
        otc_symbol="BTCUSDT.OTC",
        conventional_symbol="BTCUSDT",
        origin_timestamp_ms=t0,
        receive_timestamp_ms=t0 + 10,
        otc_mid=100.0,
        conventional_mid=100.0,
        conventional_source="BINANCE",
        is_settlement_substitute=True,  # forbidden!
    )
    bad_batch = MicrostructureBatch(
        provenance=bad_prov,
        ticks=_valid_ticks(10),
        order_books=(inverted_ob,),
        reference_quotes=(bad_ref,),
    )
    fail = validate_microstructure_infrastructure_batch(bad_batch, feed_contract=contract)
    assert fail["valid"] is False
    assert "PROVENANCE_SYNTHETIC_OR_UNAUTHORIZED_ORIGIN" in fail["reasons"]
    assert "PROVENANCE_SHA256_INVALID" in fail["reasons"]
    assert "ORDER_BOOK_INVALID:1" in fail["reasons"]
    assert "REFERENCE_MARKET_QUOTE_INVALID:1" in fail["reasons"]


# ---------------------------------------------------------------------------
# 4. Isolated Neon Staging Verification Harness (Strictly Offline)
# ---------------------------------------------------------------------------


def test_offline_neon_staging_harness_verifies_all_7_properties() -> None:
    report = run_offline_neon_staging_harness()
    assert report["live_neon_connected"] is False
    assert report["psycopg_installed_by_harness"] is False
    assert report["staging_validated"] is False
    assert report["requires_human_authorization_for_real_staging"] is True
    assert report["credentials_redacted"] is True
    assert report["properties_total"] == 7
    assert report["properties_passed"] == 7
    assert report["all_offline_checks_passed"] is True
    assert report["operational_decision"] == "AGUARDAR"


# ---------------------------------------------------------------------------
# 5. Prospective Validation Immutable Hash-Chained Ledger & Evaluation
# ---------------------------------------------------------------------------


def test_prospective_ledger_chain_tamper_detection_and_cutoff_guard() -> None:
    ledger = ProspectiveValidationLedger()

    # Must reject timestamp <= DEV_CUTOFF_MS (frozen holdout / dev protection)
    with pytest.raises(ValueError):
        ledger.append_prediction(
            signal_id="OLD-1",
            timestamp_ms=DEV_CUTOFF_MS,
            symbol="BTCUSDT.OTC",
            timeframe="M5",
            direction="CALL",
            calibrated_prob=0.58,
            prob_lcb_95=0.56,
            regime="FAVORABLE",
        )

    # Append valid prediction, abstention, and official outcome
    t1 = DEV_CUTOFF_MS + 60_000
    ledger.append_prediction(
        signal_id="FUT-1",
        timestamp_ms=t1,
        symbol="BTCUSDT.OTC",
        timeframe="M5",
        direction="CALL",
        calibrated_prob=0.58,
        prob_lcb_95=0.56,
        regime="FAVORABLE",
    )
    ledger.append_abstention(
        timestamp_ms=t1 + 60_000,
        symbol="EURUSD.OTC",
        timeframe="M1",
        reason="EV_LCB_BELOW_BREAKEVEN",
        regime="ADVERSE_LOSS_REGIME",
        prob_lcb_95=0.49,
    )
    ledger.append_official_outcome(
        signal_id="FUT-1",
        broker_operation_id="XG-FUT-0001",
        timestamp_ms=t1 + 300_000,
        symbol="BTCUSDT.OTC",
        timeframe="M5",
        official_result="WIN",
        payout=0.80,
        costs=0.0,
        origin="OFFICIAL_BROKER_EXPORT",
    )

    assert ledger.verify_chain_integrity()["valid"] is True

    # Evaluate M1/M5/M15 -> only 1 outcome (< 30) -> BLOCKED_AGUARDAR
    ev = evaluate_prospective_readiness(ledger)
    assert ev["status"] == "BLOCKED_AGUARDAR"
    assert ev["operational_decision"] == "AGUARDAR"
    assert ev["bh_fdr_survivors"] == 0
    assert ev["bonferroni_survivors"] == 0
    assert ev["timeframes"]["M5"]["n_official_outcomes"] == 1
    assert ev["timeframes"]["M1"]["n_abstentions"] == 1

    # Tamper payload directly -> chain integrity MUST fail closed
    ledger._entries[0].payload["direction"] = "PUT"
    tampered = ledger.verify_chain_integrity()
    assert tampered["valid"] is False
    assert tampered["reason"] == "ENTRY_HASH_TAMPERED"
    ev_tampered = evaluate_prospective_readiness(ledger)
    assert ev_tampered["status"] == "BLOCKED_TAMPERED_LEDGER"


# ---------------------------------------------------------------------------
# 6. Full Front D Audit & Guardrails Preservation
# ---------------------------------------------------------------------------


def test_front_d_full_audit_preserves_all_guardrails_and_baseline() -> None:
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert HOLDOUT == "FROZEN_AND_UNTOUCHED"
    assert LIVE_COLLECTION_ENABLED is False
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert OPERATIONAL_DECISION == "AGUARDAR"

    audit = run_front_d_infrastructure_audit()
    assert audit["minimal_frozen_baseline"]["passed"] is True
    assert audit["xglobal_matrix"]["progress_label"] == "0/8"
    assert audit["reconciliation_baseline"]["progress_label"] == "0/30"
    assert audit["neon_staging_offline_harness"]["all_offline_checks_passed"] is True
    assert audit["neon_staging_offline_harness"]["staging_validated"] is False
    assert audit["prospective_validation_baseline"]["status"] == "BLOCKED_AGUARDAR"
    assert audit["operational_decision"] == "AGUARDAR"
    # Must be cleanly JSON-serializable
    assert len(json.dumps(audit)) > 500
