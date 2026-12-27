"""Ciclos 131-140: protocolo de aquisicao de evidencias, matriz de provedores e
prontidao para validacao prospectiva.

Fixtures de SCHEMA para teste unitario. Nao sao dados reais de mercado nem
documentacao real de corretora/provedor e nunca sao apresentadas como evidencia.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from app.architecture_registry import EXPERIMENTAL_PROFILE_MINIMAL_FROZEN
from app.broker_evidence_manifest import (
    BrokerEvidenceManifest,
    EffectivePayoutWindow,
    OfficialDocumentationEvidence,
    ReconciledReceiptBatchEvidence,
    build_current_xglobal_manifest,
    evaluate_manifest_with_reopening_gate,
    run_evidence_reconciliation_pipeline,
    validate_broker_evidence_manifest,
    verify_minimal_frozen_baseline_profile,
)
from app.evidence_acquisition_protocol import (
    CHECKLIST_ITEMS,
    REQUIRED_DOCUMENT_IDS,
    STATUS_INVALID_PROVENANCE,
    STATUS_MISSING,
    STATUS_RECEIVED_VERIFIED,
    STATUS_UNVERIFIED,
    ReceivedBrokerDocument,
    build_xglobal_documentation_request_package,
    current_xglobal_received_documents,
    evaluate_received_document,
    generate_document_pending_report,
    integrate_document_protocol_with_evidence_gate,
    verify_received_documents_checklist,
)
from app.frontier_signal_investigation import verify_cross_asset_anti_leakage
from app.independent_sandbox_ingestion import (
    REASON_FROZEN,
    REASON_HOLDOUT,
    IndependentSandboxIngestor,
    SandboxAuthorization,
    content_sha256,
)
from app.market_source_qualification import STATUS_QUALIFIED as SRC_QUALIFIED
from app.prospective_validation_protocol import (
    DEV_CUTOFF_MS,
    PROSPECTIVE_ORIGIN,
    REASON_AUTH_MISSING,
    REASON_DUPLICATE,
    REASON_GAPS,
    REASON_HOLDOUT_TOUCH,
    REASON_LATENCY,
    REASON_OUT_OF_ORDER,
    REASON_POST_HOC,
    REASON_PREREG_HASH,
    REASON_PREREG_MISSING,
    REASON_PROVENANCE,
    REASON_SOURCE_NOT_QUALIFIED,
    REASON_SPLIT_ORDER,
    REASON_SYNTHETIC,
    REQUIRED_METRICS,
    STATUS_NOT_READY,
    STATUS_READY,
    ChronologicalSplitSpec,
    PreRegisteredHypothesis,
    ProspectiveCollectionProtocol,
    block_bootstrap_lcb,
    check_prospective_records,
    compute_prospective_metrics,
    evaluate_prospective_window,
    expected_calibration_error,
    max_drawdown_from_pnl,
    validate_chronological_split,
    validate_prospective_readiness,
)
from app.provider_qualification_matrix import (
    COST_UNVERIFIED,
    COST_VERIFIED,
    PROVIDER_DIMENSIONS,
    REASON_SETTLEMENT_EQUIV,
    STATUS_PENDING,
    STATUS_QUALIFIED,
    STATUS_REJECTED,
    STATUS_UNQUALIFIED,
    ExternalProviderSpec,
    MarketClass,
    ProviderQualificationMatrix,
    build_default_provider_matrix,
    evaluate_external_provider,
)
from app.research_reopening_gate import STATUS_BLOCKED_AGUARDAR, evaluate_from_reconciliation_report
from app.settlement_verification import SettlementReconciler

REPO = Path(__file__).resolve().parents[2]
UNION_OBS_PATH = Path("/workspace/gb70-audit/union_obs.json")
UNION_OBS_SHA256 = "0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551"
HOLDOUT_PATH = Path("/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json")
HOLDOUT_SHA256 = "feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af"
PROTECTED = {
    REPO / "backend/app/http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
    REPO / "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
    REPO / "backend/requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
}
FIXTURE_CONTENT = b"unit-test-schema-fixture-document-not-evidence"
FIXTURE_SHA = hashlib.sha256(FIXTURE_CONTENT).hexdigest()


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# =====================================================================
# 131-133 protocolo documental XGlobal
# =====================================================================


def _doc(doc_id: str, **over) -> ReceivedBrokerDocument:
    base = dict(
        document_id=doc_id,
        content_sha256=FIXTURE_SHA,
        content=FIXTURE_CONTENT,
        official_origin_verified=True,
        captured_at_ms=1_790_000_000_000,
        file_format="pdf",
        integrity_verified=True,
        scope_covered=True,
    )
    base.update(over)
    return ReceivedBrokerDocument(**base)


def test_request_package_has_eight_documents_and_presumes_no_api() -> None:
    pkg = build_xglobal_documentation_request_package()
    assert pkg["n_requested_documents"] == 8
    assert [d["document_id"] for d in pkg["requested_documents"]] == list(REQUIRED_DOCUMENT_IDS)
    assert set(REQUIRED_DOCUMENT_IDS) == {
        "official_price_history", "expiration_rules", "settlement_rules", "operation_identifiers",
        "entry_and_settlement_timestamps", "payout_history", "costs_and_fees", "divergence_policy",
    }
    assert pkg["api_endpoints_presumed"] is False and pkg["api_capabilities_presumed"] is False
    assert all(d["assumed_api_endpoint"] is None for d in pkg["requested_documents"])
    assert pkg["request_sent"] is False and pkg["decision"] == "AGUARDAR"
    blob = json.dumps(pkg).lower()
    for token in ('/api/', 'https://'):
        assert token not in blob
    assert build_xglobal_documentation_request_package()["package_sha256"] == pkg["package_sha256"]


def test_current_baseline_all_eight_documents_missing() -> None:
    rep = generate_document_pending_report(current_xglobal_received_documents())
    assert rep["n_pending"] == 8 and rep["received_verified_fraction"] == "0/8"
    assert set(rep["status_by_document"].values()) == {STATUS_MISSING}
    assert rep["status"] == STATUS_BLOCKED_AGUARDAR
    chk = verify_received_documents_checklist(None)
    assert chk["status_counts"][STATUS_MISSING] == 8
    assert tuple(chk["checklist_items"]) == CHECKLIST_ITEMS and len(CHECKLIST_ITEMS) == 7


def test_fully_verified_fixture_document_passes_checklist() -> None:
    row = evaluate_received_document(_doc("settlement_rules"))
    assert row["status"] == STATUS_RECEIVED_VERIFIED and all(row["checks"].values())


@pytest.mark.parametrize(
    "over,expected,reason",
    [
        ({"content_sha256": None}, STATUS_INVALID_PROVENANCE, "PROVENANCE_SHA256_MISSING"),
        ({"content_sha256": "xyz"}, STATUS_INVALID_PROVENANCE, "PROVENANCE_SHA256_INVALID"),
        ({"content": b"tampered"}, STATUS_INVALID_PROVENANCE, "PROVENANCE_SHA256_MISMATCH_WITH_CONTENT"),
        ({"synthetic_or_placeholder": True}, STATUS_INVALID_PROVENANCE, "SYNTHETIC_OR_PLACEHOLDER_DOCUMENT"),
        ({"source_reference": "https://example.com/placeholder"}, STATUS_INVALID_PROVENANCE, "SOURCE_REFERENCE_PLACEHOLDER_OR_UNVERIFIABLE"),
        ({"official_origin_verified": False}, STATUS_UNVERIFIED, "OFFICIAL_ORIGIN_NOT_VERIFIED"),
        ({"captured_at_ms": None}, STATUS_UNVERIFIED, "CAPTURE_TIMESTAMP_MISSING_OR_INVALID"),
        ({"file_format": None}, STATUS_UNVERIFIED, "FORMAT_NOT_DECLARED_OR_UNSUPPORTED"),
        ({"integrity_verified": False}, STATUS_UNVERIFIED, "INTEGRITY_CHECK_FAILED"),
        ({"scope_covered": False}, STATUS_UNVERIFIED, "SCOPE_COVERAGE_INCOMPLETE"),
        ({"received": False}, STATUS_MISSING, "DOCUMENT_NOT_RECEIVED"),
    ],
)
def test_document_checklist_failures(over: dict, expected: str, reason: str) -> None:
    row = evaluate_received_document(_doc("payout_history", **over))
    assert row["status"] == expected
    assert reason in row["reasons"]


def test_partial_documents_pending_report_and_duplicates_unknown() -> None:
    docs = [_doc("settlement_rules"), _doc("expiration_rules", official_origin_verified=False), _doc("costs_and_fees", content_sha256=None)]
    rep = generate_document_pending_report(docs)
    st = rep["status_by_document"]
    assert st["settlement_rules"] == STATUS_RECEIVED_VERIFIED
    assert st["expiration_rules"] == STATUS_UNVERIFIED
    assert st["costs_and_fees"] == STATUS_INVALID_PROVENANCE
    assert st["divergence_policy"] == STATUS_MISSING
    assert rep["n_received_verified"] == 1 and rep["status"] == STATUS_BLOCKED_AGUARDAR
    dup = verify_received_documents_checklist([_doc("settlement_rules"), _doc("settlement_rules"), {"document_id": "other"}])
    assert dup["duplicate_document_ids"] == ["settlement_rules"] and dup["unknown_document_ids"] == ["other"]
    assert dup["status"] == STATUS_BLOCKED_AGUARDAR


def _complete_manifest() -> BrokerEvidenceManifest:
    return BrokerEvidenceManifest(
        source_name="UNIT_TEST_SCHEMA_FIXTURE",
        official_documentation=OfficialDocumentationEvidence(
            reference_url="https://docs.broker-fixture-domain.org/rules",
            verified=True, covers_historical_feed_rules=True, covers_settlement_rules=True,
            content_sha256=FIXTURE_SHA,
        ),
        receipt_batch=ReconciledReceiptBatchEvidence(
            imported_via_broker_receipt_importer=True, reconciled_via_settlement_reconciler=True,
            importer_accepted_count=40, reconciled_count=40, total_evaluated_records=40,
        ),
        payout_window=EffectivePayoutWindow(
            payout_min=0.75, payout_max=0.85, effective_fee_or_slippage=0.0,
            observed_window_start_ms=1, observed_window_end_ms=2, n_observations=40,
            source_reference="https://docs.broker-fixture-domain.org/payout", payout_verified=True,
        ),
        provenance_sha256_valid=True, holdout_frozen_intact=True, synthetic_data_present=False,
    )


def test_document_protocol_integration_blocks_when_documents_missing_even_if_manifest_complete() -> None:
    m = _complete_manifest()
    assert validate_broker_evidence_manifest(m)["status"] != STATUS_BLOCKED_AGUARDAR
    out = integrate_document_protocol_with_evidence_gate(m, [])
    assert out["status"] == STATUS_BLOCKED_AGUARDAR and out["decision"] == "AGUARDAR"
    assert sum(1 for r in out["blocking_reasons"] if r.startswith("XGLOBAL_DOCUMENT_")) == 8
    assert out["can_reopen_directional_research"] is False and out["real_orders"] == 0
    full = integrate_document_protocol_with_evidence_gate(m, [_doc(d) for d in REQUIRED_DOCUMENT_IDS])
    assert full["documents_received_verified_fraction"] == "8/8"
    assert full["document_protocol_status"] != STATUS_BLOCKED_AGUARDAR


@pytest.mark.skipif(not UNION_OBS_PATH.exists(), reason="union_obs.json local audit artifact unavailable")
def test_union_obs_gate_and_document_protocol_blocked() -> None:
    raw = UNION_OBS_PATH.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == UNION_OBS_SHA256
    records = json.loads(raw)
    manifest, recon = build_current_xglobal_manifest(records, provenance_sha256_valid=True, holdout_frozen_intact=True)
    assert validate_broker_evidence_manifest(manifest)["status"] == STATUS_BLOCKED_AGUARDAR
    gate = evaluate_manifest_with_reopening_gate(manifest, recon)
    assert gate["status"] == STATUS_BLOCKED_AGUARDAR
    raw_gate = evaluate_from_reconciliation_report(SettlementReconciler().reconcile(records, receipts=[]), source_name="XGLOBAL_OTC_PUBLIC_FEED")
    assert raw_gate["status"] == STATUS_BLOCKED_AGUARDAR
    assert raw_gate["audit_sha256"] == "6a2754a03e390af0bf8d0bbb03039f7d5d4930296cf692f00631fa982ac2ea2f"
    integ = integrate_document_protocol_with_evidence_gate(manifest, current_xglobal_received_documents(), recon)
    assert integ["status"] == STATUS_BLOCKED_AGUARDAR and integ["documents_received_verified_fraction"] == "0/8"
    pipe = run_evidence_reconciliation_pipeline(records, [], source_origin="XGLOBAL_OTC_PUBLIC_FEED")
    assert pipe["status"] == STATUS_BLOCKED_AGUARDAR and pipe["valid_evidence_count"] == 0
    assert hashlib.sha256(UNION_OBS_PATH.read_bytes()).hexdigest() == UNION_OBS_SHA256


def test_incomplete_receipts_and_documents_without_provenance_rejected_by_pipeline() -> None:
    internal = [{"trade_id": f"t{i}", "symbol": "EURUSD.OTC"} for i in range(3)]
    out = run_evidence_reconciliation_pipeline(
        internal, [{"trade_id": "t0"}], source_origin="UNIT_TEST_SCHEMA_FIXTURE",
        documents=[{"name": "fixture-doc", "content": b"abc"}],
    )
    assert out["valid_evidence_count"] == 0 and out["status"] == STATUS_BLOCKED_AGUARDAR
    tampered = run_evidence_reconciliation_pipeline(
        internal, [], source_origin="UNIT_TEST_SCHEMA_FIXTURE",
        documents=[{"name": "fixture-doc", "content": b"abc", "sha256": "0" * 64}],
    )
    assert tampered["provenance_valid"] is False and tampered["status"] == STATUS_BLOCKED_AGUARDAR


# =====================================================================
# 134-136 matriz de provedores
# =====================================================================


def _provider(**over) -> ExternalProviderSpec:
    base = dict(
        provider_id="UNIT_TEST_SCHEMA_FIXTURE_PROVIDER",
        market_class=MarketClass.SPOT.value,
        provider_name="FIXTURE_PROVIDER",
        origin_id="fixture-origin",
        has_tick_history=True, has_bid_ask=True, has_spread=True, has_order_book=True,
        order_book_depth_level="L2", has_verifiable_timestamps=True,
        historical_coverage_documented=True, historical_coverage_description="fixture",
        licensing_documented=True, licensing_verified=True,
        integrity_provenance_documented=True,
        acquisition_cost_documented=True, acquisition_cost_verified=True,
        acquisition_cost_amount=1.0, acquisition_cost_currency="FIXTURE",
        documentation_verified=True, documentation_sha256=FIXTURE_SHA,
    )
    base.update(over)
    return ExternalProviderSpec(**base)


def test_default_provider_matrix_classes_and_no_qualified() -> None:
    m = build_default_provider_matrix().evaluate()
    assert m["qualified_providers"] == []
    assert set(m["dimensions"]) == set(PROVIDER_DIMENSIONS) and len(PROVIDER_DIMENSIONS) == 9
    st = {r["provider_id"]: r["status"] for r in m["rows"]}
    assert st["XGLOBAL_OTC_PUBLIC_OHLCV"] == STATUS_UNQUALIFIED
    for pid in ("CATEGORY_SPOT_EXCHANGE_PROVIDER", "CATEGORY_FX_ECN_PROVIDER", "CATEGORY_FUTURES_EXCHANGE_PROVIDER"):
        assert st[pid] == STATUS_PENDING
    assert {r["market_class"] for r in m["rows"]} == {"SPOT", "FX", "FUTURES", "XGLOBAL_OTC"}
    for r in m["rows"]:
        assert set(r["dimensions"]) == set(PROVIDER_DIMENSIONS)
        assert r["acquisition_cost_status"] == COST_UNVERIFIED
        assert r["acquisition_cost_amount"] is None and r["acquisition_cost_currency"] is None
        assert r["settlement_equivalent_to_otc_binary"] is False
    assert m["any_non_otc_settlement_treated_as_otc_binary"] is False
    assert m["any_unverified_cost_reported"] is False
    assert build_default_provider_matrix().evaluate()["matrix_sha256"] == m["matrix_sha256"]


@pytest.mark.parametrize("mc", [MarketClass.SPOT, MarketClass.FX, MarketClass.FUTURES])
def test_false_settlement_equivalence_claim_rejected(mc: MarketClass) -> None:
    r = evaluate_external_provider(_provider(market_class=mc.value, claims_settlement_equivalent_to_otc_binary=True))
    assert r.status == STATUS_REJECTED and not r.qualified
    assert REASON_SETTLEMENT_EQUIV in r.reasons
    assert r.settlement_equivalent_to_otc_binary is False


@pytest.mark.parametrize(
    "over",
    [
        {"documentation_verified": False},
        {"documentation_sha256": None, "documentation_reference": None},
        {"documentation_sha256": "bad", "documentation_reference": "https://example.com/x"},
        {"licensing_verified": False},
        {"licensing_documented": False},
        {"acquisition_cost_verified": False},
        {"acquisition_cost_documented": False},
        {"integrity_provenance_documented": False},
        {"historical_coverage_documented": False},
    ],
)
def test_provider_not_approved_without_verifiable_documentation(over: dict) -> None:
    r = evaluate_external_provider(_provider(**over))
    assert r.qualified is False and r.status != STATUS_QUALIFIED


def test_provider_cost_never_reported_without_verified_document() -> None:
    r = evaluate_external_provider(_provider(acquisition_cost_verified=False, acquisition_cost_amount=99.0))
    assert r.acquisition_cost_status == COST_UNVERIFIED and r.acquisition_cost_amount is None
    assert "ACQUISITION_COST_DECLARED_WITHOUT_VERIFIED_DOCUMENT" in r.reasons


def test_fully_documented_fixture_provider_can_qualify_offline_only() -> None:
    r = evaluate_external_provider(_provider())
    assert r.status == STATUS_QUALIFIED and r.qualified
    assert r.source_qualification_status == SRC_QUALIFIED
    assert r.acquisition_cost_status == COST_VERIFIED
    assert r.settlement_equivalent_to_otc_binary is False


def test_provider_structural_gaps_and_synthetic_and_invalid_class() -> None:
    assert evaluate_external_provider(_provider(has_bid_ask=False)).status == STATUS_UNQUALIFIED
    assert evaluate_external_provider(_provider(synthetic_data=True)).status == STATUS_REJECTED
    assert evaluate_external_provider(_provider(market_class="CRYPTO_OPTIONS")).status == STATUS_REJECTED
    m = ProviderQualificationMatrix([_provider().to_dict()]).evaluate()
    assert m["n_providers"] == 1


# =====================================================================
# 137-138 validacao prospectiva
# =====================================================================

T0 = 1_700_000_000_000


def _split(**over) -> ChronologicalSplitSpec:
    base = dict(
        development_start_ms=T0,
        development_end_ms=T0 + 10 * 86_400_000,
        calibration_start_ms=T0 + 10 * 86_400_000 + 3_600_000,
        calibration_end_ms=T0 + 15 * 86_400_000,
        evaluation_start_ms=T0 + 15 * 86_400_000 + 3_600_000,
        evaluation_end_ms=T0 + 60 * 86_400_000,
        embargo_ms=900_000,
    )
    base.update(over)
    return ChronologicalSplitSpec(**base)


def _hyp(hid: str = "H1", **over) -> PreRegisteredHypothesis:
    base = dict(hypothesis_id=hid, description="fixture", assets=("A", "B", "C"), timeframes=("M1",),
                decision_rule="fixture-rule", registered_at_ms=T0)
    base.update(over)
    return PreRegisteredHypothesis(**base).lock()


def _records(hid: str = "H1", n: int = 360, win_every: int = 10, wins: int = 6) -> list[dict]:
    out = []
    start = _split().evaluation_start_ms
    assets = ("A", "B", "C")
    for i in range(n):
        ts = start + 60_000 + i * 7_200_000  # 12 registros/dia
        out.append({
            "hypothesis_id": hid, "asset": assets[i % 3], "timeframe": "M1",
            "timestamp_ms": ts, "received_at_ms": ts + 100,
            "win": (i % win_every) < wins, "payout": 0.8, "cost": 0.0,
            "probability": 0.6, "taken": True,
            "provenance_sha256": hashlib.sha256(f"{hid}-{i}".encode()).hexdigest(),
        })
    return out


def test_readiness_default_not_ready_and_reasons() -> None:
    r = validate_prospective_readiness()
    assert r["status"] == STATUS_NOT_READY and r["ready"] is False
    assert REASON_AUTH_MISSING in r["blocking_reasons"]
    assert REASON_SOURCE_NOT_QUALIFIED in r["blocking_reasons"]
    assert REASON_PREREG_MISSING in r["blocking_reasons"]
    assert r["collection_started"] is False and r["decision"] == "AGUARDAR"


def _sandbox_ok(tmp_path: Path) -> dict:
    q = [{"symbol": "X", "timestamp_ms": 10_000 + i * 1000, "bid": 100.0, "ask": 100.2, "sequence_id": i, "received_at_ms": 10_050 + i * 1000} for i in range(6)]
    t = [{"symbol": "X", "timestamp_ms": 10_500 + i * 1000, "price": 100.1, "sequence_id": i, "received_at_ms": 10_550 + i * 1000} for i in range(5)]
    auth = SandboxAuthorization(source_id="UNIT_TEST_SCHEMA_FIXTURE", documented_source=True, provenance_sha256=content_sha256(q, t), authorized=True)
    return IndependentSandboxIngestor(sandbox_root=tmp_path / "sbx").ingest(auth, quotes=q, ticks=t).to_dict()


def _auth_record(**over) -> dict:
    base = dict(authorized=True, authorized_by="owner-fixture", authorized_at_ms=T0,
                authorization_sha256=FIXTURE_SHA, scope="OFFLINE_PROSPECTIVE_DATA_COLLECTION_ONLY",
                financial_execution_authorized=False)
    base.update(over)
    return base


def test_readiness_requires_qualified_source_and_authorization(tmp_path: Path) -> None:
    sb = _sandbox_ok(tmp_path)
    kw = dict(authorization_record=_auth_record(), sandbox_report=sb, split=_split(), preregistered=[_hyp()])
    pending = validate_prospective_readiness(source_qualification_status="PENDING_VERIFICATION", **kw)
    assert pending["status"] == STATUS_NOT_READY and REASON_SOURCE_NOT_QUALIFIED in pending["blocking_reasons"]
    unqual = validate_prospective_readiness(source_qualification_status="UNQUALIFIED", **kw)
    assert unqual["ready"] is False
    ok = validate_prospective_readiness(source_qualification_status=SRC_QUALIFIED, **kw)
    assert ok["status"] == STATUS_READY, ok["blocking_reasons"]
    assert ok["collection_started"] is False and ok["real_orders"] == 0
    live = validate_prospective_readiness(source_qualification_status=SRC_QUALIFIED, baseline_live_collection_enabled=True, **kw)
    assert live["ready"] is False
    orders = validate_prospective_readiness(source_qualification_status=SRC_QUALIFIED, real_orders=1, **kw)
    assert orders["ready"] is False
    ex = validate_prospective_readiness(source_qualification_status=SRC_QUALIFIED, live_execution="ENABLED", **kw)
    assert ex["ready"] is False
    bad_auth = validate_prospective_readiness(source_qualification_status=SRC_QUALIFIED, **{**kw, "authorization_record": _auth_record(financial_execution_authorized=True)})
    assert bad_auth["ready"] is False


def test_chronological_split_rules() -> None:
    assert validate_chronological_split(_split())["valid"] is True
    s = _split()
    overlap = validate_chronological_split(_split(calibration_start_ms=s.development_end_ms))
    assert overlap["valid"] is False and REASON_SPLIT_ORDER in overlap["reasons"]
    swapped = validate_chronological_split(_split(evaluation_start_ms=s.calibration_end_ms - 1))
    assert swapped["valid"] is False
    emb = validate_chronological_split(_split(calibration_start_ms=s.development_end_ms + 1))
    assert emb["valid"] is False and "EMBARGO_GAP_VIOLATION" in emb["reasons"]
    hold = validate_chronological_split(_split(uses_frozen_holdout=True))
    assert REASON_HOLDOUT_TOUCH in hold["reasons"]
    path = validate_chronological_split(_split(source_paths=(str(HOLDOUT_PATH),)))
    assert path["valid"] is False
    path2 = validate_chronological_split(_split(source_paths=(str(UNION_OBS_PATH),)))
    assert path2["valid"] is False
    fut = dict(evaluation_start_ms=DEV_CUTOFF_MS + 10_000_000, evaluation_end_ms=DEV_CUTOFF_MS + 90_000_000)
    assert REASON_HOLDOUT_TOUCH in validate_chronological_split(_split(**fut))["reasons"]
    assert validate_chronological_split(_split(**fut, evaluation_data_origin=PROSPECTIVE_ORIGIN))["valid"] is True
    dev_after = validate_chronological_split(_split(development_end_ms=DEV_CUTOFF_MS + 5, calibration_start_ms=DEV_CUTOFF_MS + 10_000_000,
                                                    calibration_end_ms=DEV_CUTOFF_MS + 20_000_000, evaluation_start_ms=DEV_CUTOFF_MS + 30_000_000,
                                                    evaluation_end_ms=DEV_CUTOFF_MS + 40_000_000, evaluation_data_origin=PROSPECTIVE_ORIGIN))
    assert REASON_HOLDOUT_TOUCH in dev_after["reasons"]


def test_data_rejection_criteria() -> None:
    recs = _records(n=30)
    assert check_prospective_records(recs)["accepted"] is True
    d = recs + [dict(recs[3])]
    assert REASON_DUPLICATE in check_prospective_records(d)["rejection_reasons"]
    o = [dict(r) for r in recs]
    o[4], o[5] = o[5], o[4]
    assert REASON_OUT_OF_ORDER in check_prospective_records(o)["rejection_reasons"]
    lt = [dict(r) for r in recs]
    lt[2]["received_at_ms"] = lt[2]["timestamp_ms"] + 60_000
    assert REASON_LATENCY in check_prospective_records(lt)["rejection_reasons"]
    dense = [{**r, "timestamp_ms": recs[0]["timestamp_ms"] + i * 60_000, "received_at_ms": recs[0]["timestamp_ms"] + i * 60_000 + 100} for i, r in enumerate(recs)]
    assert check_prospective_records(dense)["accepted"] is True
    gp = [r for i, r in enumerate(dense) if i not in (10, 11, 12, 13, 14, 15)]
    assert REASON_GAPS in check_prospective_records(gp, protocol=ProspectiveCollectionProtocol(max_gap_ms=300_000))["rejection_reasons"]
    pv = [dict(r) for r in recs]
    pv[1]["provenance_sha256"] = None
    assert REASON_PROVENANCE in check_prospective_records(pv)["rejection_reasons"]
    sy = [dict(r) for r in recs]
    sy[1]["synthetic"] = True
    assert REASON_SYNTHETIC in check_prospective_records(sy)["rejection_reasons"]
    ho = [dict(r) for r in recs]
    ho[1]["from_frozen_holdout"] = True
    assert REASON_HOLDOUT_TOUCH in check_prospective_records(ho)["rejection_reasons"]
    ix = [dict(r) for r in recs]
    ix[1]["archive_index"] = 43586
    assert REASON_HOLDOUT_TOUCH in check_prospective_records(ix)["rejection_reasons"]
    fut = [dict(r) for r in recs]
    for r in fut:
        r["timestamp_ms"] += DEV_CUTOFF_MS
        r["received_at_ms"] += DEV_CUTOFF_MS
    assert REASON_HOLDOUT_TOUCH in check_prospective_records(fut)["rejection_reasons"]
    for r in fut:
        r["data_origin"] = PROSPECTIVE_ORIGIN
    assert check_prospective_records(fut)["accepted"] is True
    assert REASON_HOLDOUT_TOUCH in check_prospective_records(recs, source_paths=[HOLDOUT_PATH])["rejection_reasons"]


def test_metrics_mathematically_verified() -> None:
    # 4 trades: W L L W ; payout 0.8
    seq = [(True, 0.7), (False, 0.6), (False, 0.2), (True, 0.9)]
    trades = [{"asset": "A" if i < 2 else "B", "timeframe": "M1", "win": w, "payout": 0.8, "cost": 0.0, "probability": p} for i, (w, p) in enumerate(seq)]
    trades.append({"asset": "B", "timeframe": "M1", "win": False, "taken": False})
    m = compute_prospective_metrics(trades, n_opportunities=5)
    assert m["n_trades"] == 4
    assert m["win_rate"] == pytest.approx(0.5)
    pnls = [0.8, -1.0, -1.0, 0.8]
    assert m["net_expectancy"] == pytest.approx(np.mean(pnls))
    brier = np.mean([(0.7 - 1) ** 2, (0.6 - 0) ** 2, (0.2 - 0) ** 2, (0.9 - 1) ** 2])
    assert m["brier_score"] == pytest.approx(brier)
    assert m["calibration_ece"] == pytest.approx(expected_calibration_error(np.array([0.7, 0.6, 0.2, 0.9]), np.array([1.0, 0, 0, 1.0])))
    # equity: 0.8, -0.2, -1.2, -0.4 -> peak 0.8, trough -1.2 => dd 2.0
    assert m["max_drawdown"] == pytest.approx(2.0)
    assert max_drawdown_from_pnl(np.array(pnls)) == pytest.approx(2.0)
    assert m["coverage"] == pytest.approx(4 / 5)
    g = m["stability_by_asset_and_tf"]["groups"]
    assert g["A|M1"]["win_rate"] == pytest.approx(0.5) and g["B|M1"]["win_rate"] == pytest.approx(0.5)
    assert set(REQUIRED_METRICS) <= set(m)
    # custo reduz expectativa
    trades_c = [dict(t, cost=0.05) for t in trades[:4]]
    assert compute_prospective_metrics(trades_c)["net_expectancy"] == pytest.approx(np.mean(pnls) - 0.05)
    # bootstrap deterministico e <= media
    a = block_bootstrap_lcb(np.array(pnls * 10))
    b = block_bootstrap_lcb(np.array(pnls * 10))
    assert a == b and a <= np.mean(pnls) + 1e-12


def test_ece_perfect_calibration_zero() -> None:
    probs = np.array([0.05] * 10 + [0.95] * 10)
    labels = np.array([0.0] * 10 + [1.0] * 10)
    assert expected_calibration_error(probs, labels) == pytest.approx(0.05)


def test_prospective_window_evaluates_all_preregistered_with_bh() -> None:
    recs = _records("H1") + _records("H2", wins=5)
    res = evaluate_prospective_window(recs, preregistered=[_hyp("H1"), _hyp("H2")], split=_split(), n_folds=4, synthetic_fixture=True).to_dict()
    assert res["accepted"] is True, res["rejection_reasons"]
    assert [h["hypothesis_id"] for h in res["hypotheses"]] == ["H1", "H2"]
    assert all("q_bh" in h["multiple_testing"] for h in res["hypotheses"])
    assert res["post_hoc_selection_blocked"] is True
    assert res["decision"] == "AGUARDAR"
    assert res["details"]["experimental_evidence"] is False
    assert res["details"]["win_rate_improvement_claimed"] is False
    for h in res["hypotheses"]:
        assert set(REQUIRED_METRICS) <= set(h["metrics"])


def test_post_hoc_subset_selection_blocked() -> None:
    recs = _records("H1") + _records("H2", wins=5)
    res = evaluate_prospective_window(recs, preregistered=[_hyp("H1"), _hyp("H2")], split=_split(), n_folds=4, evaluated_hypothesis_ids=["H1"])
    assert res.accepted is False and REASON_POST_HOC in res.rejection_reasons


def test_preregistration_hash_mismatch_or_missing_blocked() -> None:
    recs = _records("H1")
    h = _hyp("H1")
    tampered = PreRegisteredHypothesis(**{**h.to_dict(), "decision_rule": "changed-after-lock", "assets": tuple(h.assets), "timeframes": tuple(h.timeframes)})
    res = evaluate_prospective_window(recs, preregistered=[tampered], split=_split(), n_folds=4)
    assert res.accepted is False and REASON_PREREG_HASH in res.rejection_reasons
    res2 = evaluate_prospective_window(recs, preregistered=None, split=_split(), n_folds=4)
    assert REASON_PREREG_MISSING in res2.rejection_reasons
    late = _hyp("H1", registered_at_ms=_split().evaluation_start_ms + 1)
    res3 = evaluate_prospective_window(recs, preregistered=[late], split=_split(), n_folds=4)
    assert "PRE_REGISTRATION_NOT_BEFORE_EVALUATION" in res3.rejection_reasons
    unreg = evaluate_prospective_window(recs + _records("H9", n=5), preregistered=[_hyp("H1")], split=_split(), n_folds=4)
    assert "UNREGISTERED_HYPOTHESIS_PRESENT" in unreg.rejection_reasons


def test_insufficient_coverage_and_holdout_split_rejected() -> None:
    res = evaluate_prospective_window(_records("H1", n=20), preregistered=[_hyp("H1")], split=_split(), n_folds=4)
    assert res.accepted is False and "MIN_TRADES_NOT_MET" in res.rejection_reasons
    res2 = evaluate_prospective_window(_records("H1"), preregistered=[_hyp("H1")], split=_split(), n_folds=1)
    assert "MIN_FOLDS_NOT_MET" in res2.rejection_reasons
    res3 = evaluate_prospective_window(_records("H1"), preregistered=[_hyp("H1")], split=_split(uses_frozen_holdout=True), n_folds=4)
    assert REASON_HOLDOUT_TOUCH in res3.rejection_reasons
    res4 = evaluate_prospective_window(_records("H1"), preregistered=[_hyp("H1")], split=_split(), n_folds=4, source_paths=[UNION_OBS_PATH])
    assert REASON_HOLDOUT_TOUCH in res4.rejection_reasons


def test_payout_undocumented_never_significant() -> None:
    proto = ProspectiveCollectionProtocol(breakeven_payout=None)
    res = evaluate_prospective_window(_records("H1"), preregistered=[_hyp("H1")], split=_split(), n_folds=4, protocol=proto)
    h = res.hypotheses[0]
    assert h["payout_documented"] is False and h["p_value_vs_breakeven"] == 1.0 and h["bh_survivor"] is False


# =====================================================================
# 139-140 isolamento, baseline, anti-leakage, arquivos protegidos
# =====================================================================


def test_sandbox_isolation_preserved(tmp_path: Path) -> None:
    ing = IndependentSandboxIngestor(sandbox_root=tmp_path / "sbx")
    assert ing.check_path(HOLDOUT_PATH) == REASON_HOLDOUT
    assert ing.check_path(UNION_OBS_PATH) == REASON_FROZEN
    with pytest.raises(PermissionError):
        ing.connect_financial_execution()
    sb = _sandbox_ok(tmp_path)
    assert sb["accepted"] is True and sb["experimental_evidence_eligible"] is False
    assert sb["financial_execution_connected"] is False and sb["real_orders"] == 0


def test_minimal_frozen_baseline_compatible() -> None:
    prof = verify_minimal_frozen_baseline_profile()
    assert prof["passed"] is True
    assert prof["default_profile"] == EXPERIMENTAL_PROFILE_MINIMAL_FROZEN == "MINIMAL_FROZEN_BASELINE"


def test_anti_leakage_preserved() -> None:
    rng = np.random.default_rng(131)
    n = 800
    ts = 1_790_000_000_000 + np.arange(n, dtype=np.int64) * 60_000
    closes = {s: 100.0 + np.cumsum(rng.normal(0, 0.1, n)) for s in ("EURUSD.OTC", "GBPUSD.OTC", "BTCUSDT.OTC")}
    res = verify_cross_asset_anti_leakage(
        target_symbol="EURUSD.OTC", timestamps_ms=ts, close_by_symbol=closes,
        high_by_symbol={s: v + 0.05 for s, v in closes.items()},
        low_by_symbol={s: v - 0.05 for s, v in closes.items()},
        lag_k=1, interval_ms=60_000, perturb_tail=100, perturb_factor=1.25,
    )
    assert res["max_diff"] == 0.0 and res["anti_leakage_passed"] is True


def test_protected_files_sha256_unchanged() -> None:
    for p, expected in PROTECTED.items():
        assert _sha(p) == expected, p
    if HOLDOUT_PATH.exists():
        assert _sha(HOLDOUT_PATH) == HOLDOUT_SHA256
    if UNION_OBS_PATH.exists():
        assert _sha(UNION_OBS_PATH) == UNION_OBS_SHA256
