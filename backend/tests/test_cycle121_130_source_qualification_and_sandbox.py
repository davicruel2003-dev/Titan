"""Ciclos 121-130: qualificacao de fontes, pipeline de evidencias e sandbox independente.

Fixtures de SCHEMA para teste unitario. Nao sao dados reais de mercado nem
documentacao real de corretora/provedor e nunca sao apresentadas como evidencia.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from app.architecture_registry import EXPERIMENTAL_PROFILE_MINIMAL_FROZEN
from app.broker_evidence_manifest import (
    EVIDENCE_REJECTED,
    EVIDENCE_VALID,
    EvidencePipelineRunner,
    build_current_xglobal_manifest,
    evaluate_manifest_with_reopening_gate,
    generate_individual_divergence_report,
    run_evidence_reconciliation_pipeline,
    validate_broker_evidence_manifest,
)
from app.frontier_signal_investigation import verify_cross_asset_anti_leakage
from app.independent_sandbox_ingestion import (
    REASON_EXECUTION,
    REASON_FROZEN,
    REASON_HOLDOUT,
    REASON_NOT_AUTHORIZED,
    REASON_PROVENANCE,
    REASON_SYNTHETIC,
    STATUS_ACCEPTED,
    STATUS_INTEGRITY_FAILED,
    STATUS_REJECTED,
    IndependentSandboxIngestor,
    SandboxAuthorization,
    content_sha256,
)
from app.market_source_qualification import (
    STATUS_PENDING,
    STATUS_QUALIFIED,
    STATUS_UNQUALIFIED,
    ExchangeSpotOrderBookFileAdapter,
    ForexEcnTickFileAdapter,
    GenericL1L2QuoteFeedAdapter,
    IndependentMarketSourceAdapter,
    MarketDataSourceSpec,
    MarketSourceQualificationMatrix,
    SourceAccessRejected,
    XGlobalOtcPublicOhlcvSource,
    build_default_qualification_matrix,
    qualify_market_data_source,
    with_documentation,
    xglobal_otc_public_ohlcv_spec,
)
from app.research_reopening_gate import STATUS_BLOCKED_AGUARDAR
from app.settlement_verification import BrokerReceiptImporter, SettlementReconciler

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

_FIXTURE_SHA = hashlib.sha256(b"unit-test-schema-fixture-source-document").hexdigest()


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# =====================================================================
# 121-123 qualificacao de fontes e adaptadores
# =====================================================================


def _full_spec(**over) -> MarketDataSourceSpec:
    base = dict(
        source_id="UNIT_TEST_SCHEMA_FIXTURE_SOURCE",
        category="UNIT_TEST_SCHEMA_FIXTURE",
        origin_id="fixture-origin",
        venue_type="EXCHANGE_SPOT",
        provider_name="FIXTURE_PROVIDER",
        has_real_bid_ask=True,
        has_observable_spread=True,
        has_verifiable_timestamps=True,
        has_tick_history=True,
        has_market_depth=True,
        depth_level="L2",
        has_documented_settlement_rules=True,
        documentation_verified=True,
        documentation_sha256=_FIXTURE_SHA,
    )
    base.update(over)
    return MarketDataSourceSpec(**base)


def test_requirement_ids_cover_seven_requirements() -> None:
    res = qualify_market_data_source(_full_spec())
    assert len(res.requirements) == 7
    assert res.status == STATUS_QUALIFIED and res.qualified is True
    assert res.real_orders == 0 and res.live_execution_authorized is False


@pytest.mark.parametrize(
    "field,reason",
    [
        ("has_real_bid_ask", "REAL_BID_ASK_MISSING"),
        ("has_observable_spread", "OBSERVABLE_SPREAD_MISSING"),
        ("has_verifiable_timestamps", "VERIFIABLE_TIMESTAMPS_MISSING"),
        ("has_tick_history", "TICK_HISTORY_MISSING"),
        ("has_documented_settlement_rules", "DOCUMENTED_SETTLEMENT_RULES_MISSING"),
    ],
)
def test_each_structural_requirement_blocks_qualification(field: str, reason: str) -> None:
    res = qualify_market_data_source(_full_spec(**{field: False}))
    assert res.status == STATUS_UNQUALIFIED
    assert reason in res.missing_reasons


def test_origin_identification_required() -> None:
    for f in ("origin_id", "venue_type", "provider_name"):
        res = qualify_market_data_source(_full_spec(**{f: None}))
        assert res.status == STATUS_UNQUALIFIED
        assert "DATA_ORIGIN_IDENTIFICATION_INCOMPLETE" in res.missing_reasons


def test_depth_tracked_explicitly_l1_vs_l2_vs_undeclared() -> None:
    assert qualify_market_data_source(_full_spec(depth_level="L2")).depth_note == "L2_DEPTH_DECLARED_AVAILABLE"
    l1 = qualify_market_data_source(_full_spec(depth_level="L1", has_market_depth=False))
    assert l1.depth_note == "LIMITED_TO_L1_TOP_OF_BOOK" and l1.status == STATUS_QUALIFIED
    und = qualify_market_data_source(_full_spec(depth_level=None))
    assert und.status == STATUS_UNQUALIFIED and "MARKET_DEPTH_LEVEL_NOT_DECLARED" in und.missing_reasons


def test_no_approval_without_verifiable_documentation() -> None:
    unverified = qualify_market_data_source(_full_spec(documentation_verified=False))
    assert unverified.status == STATUS_PENDING and unverified.qualified is False
    no_integrity = qualify_market_data_source(_full_spec(documentation_sha256=None, documentation_reference=None))
    assert no_integrity.status == STATUS_PENDING
    assert "DOCUMENTATION_SHA256_OR_VERIFIABLE_REFERENCE_MISSING" in no_integrity.missing_reasons
    placeholder = qualify_market_data_source(_full_spec(documentation_sha256=None, documentation_reference="https://example.com/placeholder"))
    assert placeholder.qualified is False
    bad_sha = qualify_market_data_source(_full_spec(documentation_sha256="not-a-sha"))
    assert bad_sha.qualified is False
    synth = qualify_market_data_source(_full_spec(synthetic_data=True))
    assert synth.status == STATUS_UNQUALIFIED and "SYNTHETIC_DATA_PROHIBITED" in synth.missing_reasons


def test_xglobal_otc_ohlcv_rejected_with_exact_reasons() -> None:
    res = qualify_market_data_source(xglobal_otc_public_ohlcv_spec())
    assert res.status == STATUS_UNQUALIFIED and res.qualified is False
    for reason in (
        "REAL_BID_ASK_MISSING",
        "OBSERVABLE_SPREAD_MISSING",
        "TICK_HISTORY_MISSING",
        "DOCUMENTED_SETTLEMENT_RULES_MISSING",
        "DOCUMENTATION_NOT_VERIFIED",
    ):
        assert reason in res.missing_reasons
    assert res.depth_level == "NONE"
    desc = XGlobalOtcPublicOhlcvSource(xglobal_otc_public_ohlcv_spec()).describe()
    assert desc["qualification"]["status"] == STATUS_UNQUALIFIED
    assert desc["live_collection_enabled"] is False and desc["real_orders"] == 0
    with pytest.raises(SourceAccessRejected):
        XGlobalOtcPublicOhlcvSource(xglobal_otc_public_ohlcv_spec()).load_offline_file("/tmp/whatever.json")


def test_default_matrix_approves_no_unverified_source() -> None:
    m = build_default_qualification_matrix().evaluate()
    assert m["n_sources"] == 4
    assert m["qualified_sources"] == []
    assert m["any_unverified_source_approved"] is False
    assert m["status_counts"][STATUS_QUALIFIED] == 0
    assert m["status_counts"][STATUS_PENDING] == 3
    assert m["status_counts"][STATUS_UNQUALIFIED] == 1
    for row in m["rows"]:
        assert row["limitations"], row["source_id"]
        assert row["decision"] == "AGUARDAR"
    assert m["decision"] == "AGUARDAR"
    again = build_default_qualification_matrix().evaluate()
    assert again["matrix_sha256"] == m["matrix_sha256"]


def test_matrix_accepts_mapping_specs() -> None:
    m = MarketSourceQualificationMatrix([_full_spec().to_dict()])
    assert m.evaluate()["qualified_sources"] == ["UNIT_TEST_SCHEMA_FIXTURE_SOURCE"]


def _authorized_fixture_spec() -> MarketDataSourceSpec:
    return _full_spec(authorized=True, documentation_reference=None)


def test_adapters_enforce_guardrails_and_reject_unauthorized(tmp_path: Path) -> None:
    f = tmp_path / "quotes.json"
    f.write_text(json.dumps([{"symbol": "X", "timestamp_ms": 1000, "bid": 1.0, "ask": 1.2}]), encoding="utf-8")
    for cls in (GenericL1L2QuoteFeedAdapter, ExchangeSpotOrderBookFileAdapter, ForexEcnTickFileAdapter):
        assert issubclass(cls, IndependentMarketSourceAdapter)
        unauth = cls(_full_spec(authorized=False))
        with pytest.raises(SourceAccessRejected, match="SOURCE_NOT_AUTHORIZED_OR_UNDOCUMENTED"):
            unauth.load_offline_file(f)
        undoc = cls(_full_spec(authorized=True, documentation_sha256=None, documentation_reference=None))
        with pytest.raises(SourceAccessRejected, match="SOURCE_NOT_AUTHORIZED_OR_UNDOCUMENTED"):
            undoc.load_offline_file(f)
        synth = cls(with_documentation(_authorized_fixture_spec(), synthetic_data=True))
        with pytest.raises(SourceAccessRejected, match="SYNTHETIC_DATA_PROHIBITED"):
            synth.load_offline_file(f)
        ok = cls(_authorized_fixture_spec())
        assert ok.live_collection_enabled is False and ok.real_orders == 0 and ok.live_execution == "DISABLED"
        with pytest.raises(SourceAccessRejected, match="LIVE_COLLECTION_DISABLED"):
            ok.connect_live()
        with pytest.raises(SourceAccessRejected, match="FINANCIAL_EXECUTION"):
            ok.connect_execution()
        for protected in (UNION_OBS_PATH, HOLDOUT_PATH, Path("/workspace/titan-archive/m1/EURUSD.OTC.csv")):
            with pytest.raises(SourceAccessRejected, match="ISOLATION_VIOLATION"):
                ok.load_offline_file(protected)


def test_adapter_normalization_and_rejections(tmp_path: Path) -> None:
    g = GenericL1L2QuoteFeedAdapter(_authorized_fixture_spec())
    q = g.normalize_record({"symbol": "X", "timestamp_ms": 1, "bid": 1.0, "ask": 1.5})
    assert q["spread"] == pytest.approx(0.5) and q["depth_level"] == "L1"
    q2 = g.normalize_record({"symbol": "X", "timestamp_ms": 1, "bid": 1.0, "ask": 1.5, "bids": [[1.0, 2]], "asks": [[1.5, 3]]})
    assert q2["depth_level"] == "L2"
    with pytest.raises(ValueError, match="CROSSED"):
        g.normalize_record({"symbol": "X", "timestamp_ms": 1, "bid": 1.5, "ask": 1.5})
    with pytest.raises(ValueError):
        g.normalize_record({"symbol": "X", "timestamp_ms": 1, "open": 1.0, "close": 1.1})

    ob = ExchangeSpotOrderBookFileAdapter(_authorized_fixture_spec())
    book = ob.normalize_record({"symbol": "X", "timestamp_ms": 5, "bids": [[1.0, 1], [1.1, 2]], "asks": [[1.3, 1], [1.2, 4]]})
    assert book["bid"] == 1.1 and book["ask"] == 1.2 and book["depth_level"] == "L2"
    with pytest.raises(ValueError, match="MISSING_L2_LEVELS"):
        ob.normalize_record({"symbol": "X", "timestamp_ms": 5, "bid": 1.0, "ask": 1.1})

    fx = ForexEcnTickFileAdapter(_authorized_fixture_spec())
    t = fx.normalize_record({"symbol": "EURUSD", "timestamp_ms": 7, "bid": 1.10, "ask": 1.1002, "bid_volume": 1.5})
    assert t["depth_level"] == "L1" and t["bid_volume"] == 1.5

    f = tmp_path / "feed.json"
    f.write_text(json.dumps([
        {"symbol": "X", "timestamp_ms": 1, "bid": 1.0, "ask": 1.2},
        {"symbol": "X", "timestamp_ms": 2, "bid": 1.3, "ask": 1.2},
    ]), encoding="utf-8")
    out = g.load_offline_file(f)
    assert out["accepted"] == 1 and len(out["rejected"]) == 1
    assert out["file_sha256"] == _sha(f)
    assert out["experimental_evidence"] is False


# =====================================================================
# 124-126 pipeline de evidencias e divergencias
# =====================================================================


def _fixture_records(n: int, *, with_extra: bool = True, conflict_idx: tuple[int, ...] = ()) -> tuple[list[dict], list[dict]]:
    internal: list[dict] = []
    receipts: list[dict] = []
    base = 1_796_000_000_000
    iso = lambda ms: datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()  # noqa: E731
    for i in range(n):
        dec = base + i * 60_000
        internal.append({
            "id": i, "operation_id": f"OP{i}", "symbol": "EURUSD.OTC", "direction": "COMPRA", "timeframe": "1m",
            "decided_at_ms": dec, "due_at_ms": dec + 60_000, "settled_at_ms": dec + 61_000,
            "entry_close": 1.1, "exit_close": 1.2,
            "result": "LOSS" if i in conflict_idx else "WIN", "payout": 0.8,
        })
        rc = {
            "receipt_id": f"R{i}", "operation_id": f"OP{i}", "symbol": "EURUSD.OTC", "direction": "COMPRA",
            "timeframe": "1m", "execution_time_utc": iso(dec), "settlement_time_utc": iso(dec + 60_000),
            "execution_price": 1.1, "settlement_price": 1.2, "effective_payout": 0.8, "official_outcome": "WIN",
        }
        if with_extra:
            rc["signal_ts_ms"] = dec
            rc["expiration_ts_ms"] = dec + 60_000
        receipts.append(rc)
    return internal, receipts


def test_pipeline_preserves_sha256_provenance_of_documents_and_receipts() -> None:
    internal, receipts = _fixture_records(3)
    doc = b"unit-test-schema-fixture-document-bytes"
    out = run_evidence_reconciliation_pipeline(
        internal, receipts, source_origin="UNIT_TEST_SCHEMA_FIXTURE",
        documents=[{"name": "fixture-doc", "content": doc, "sha256": hashlib.sha256(doc).hexdigest()}],
    )
    ledger = out["provenance_ledger"]
    docs = [x for x in ledger if x["kind"] == "document"]
    rcs = [x for x in ledger if x["kind"] == "receipt"]
    assert docs[0]["sha256"] == hashlib.sha256(doc).hexdigest() and docs[0]["provenance_valid"] is True
    assert len(rcs) == 3 and all(len(x["submitted_sha256"]) == 64 and x["accepted"] for x in rcs)
    expected = [hashlib.sha256(json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest() for r in receipts]
    assert [x["submitted_sha256"] for x in rcs] == expected
    assert out["provenance_valid"] is True
    assert out["import_summary"]["accepted"] == 3


def test_pipeline_flags_tampered_document_provenance() -> None:
    internal, receipts = _fixture_records(2)
    out = run_evidence_reconciliation_pipeline(
        internal, receipts, source_origin="UNIT_TEST_SCHEMA_FIXTURE",
        documents=[{"name": "fixture-doc", "content": b"abc", "sha256": "0" * 64}],
    )
    assert out["provenance_valid"] is False
    assert out["valid_evidence_count"] == 0
    assert out["status"] == STATUS_BLOCKED_AGUARDAR


def test_individual_divergence_report_six_dimensions_consistent_fixture() -> None:
    internal, receipts = _fixture_records(3)
    out = run_evidence_reconciliation_pipeline(internal, receipts, source_origin="UNIT_TEST_SCHEMA_FIXTURE")
    rep = out["divergence_report"]
    assert rep["n_records"] == 3 and rep["n_broker_receipts_matched"] == 3
    for r in rep["records"]:
        assert set(r["dimensions"]) == {
            "signal_timestamp", "entry_timestamp", "reference_price",
            "expiration_timestamp", "settlement_timestamp", "financial_result",
        }
        assert all(d["status"] == "CONSISTENT" for d in r["dimensions"].values()), r["dimensions"]
        assert r["evidence_status"] == EVIDENCE_VALID
        assert len(r["broker_receipt_sha256"]) == 64
    assert rep["valid_evidence_count"] == 3
    # 3 < 30 => continua bloqueado
    assert out["status"] == STATUS_BLOCKED_AGUARDAR and out["decision"] == "AGUARDAR"


def test_individual_divergence_detects_each_dimension() -> None:
    internal, receipts = _fixture_records(6)
    iso = lambda ms: datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()  # noqa: E731
    receipts[0]["signal_ts_ms"] += 10_000
    receipts[1]["execution_time_utc"] = iso(internal[1]["decided_at_ms"] + 9_000)
    receipts[2]["execution_price"] = 1.2
    receipts[3]["expiration_ts_ms"] += 30_000
    receipts[4]["settlement_time_utc"] = iso(internal[4]["settled_at_ms"] + 30_000)
    receipts[5]["official_outcome"] = "LOSS"
    importer = BrokerReceiptImporter()
    for r in receipts:
        importer.import_receipt(r, source_origin="UNIT_TEST_SCHEMA_FIXTURE")
    rep = generate_individual_divergence_report(internal, list(importer.records)).to_dict()
    expected = ["signal_timestamp", "entry_timestamp", "reference_price", "expiration_timestamp", "settlement_timestamp", "financial_result"]
    for i, dim in enumerate(expected):
        assert rep["records"][i]["divergent_dimensions"] == [dim], (i, rep["records"][i]["dimensions"])
        assert rep["records"][i]["evidence_status"] == EVIDENCE_REJECTED
        assert "DIVERGENCE_PRESENT" in rep["records"][i]["evidence_rejection_reasons"]
    assert rep["records_with_any_divergence"] == 6
    assert rep["valid_evidence_count"] == 0


def test_receipt_without_signal_or_expiration_fields_is_unverifiable_not_valid() -> None:
    internal, receipts = _fixture_records(2, with_extra=False)
    out = run_evidence_reconciliation_pipeline(internal, receipts, source_origin="UNIT_TEST_SCHEMA_FIXTURE")
    for r in out["divergence_report"]["records"]:
        assert r["dimensions"]["signal_timestamp"]["status"] == "BROKER_FIELD_MISSING"
        assert r["dimensions"]["expiration_timestamp"]["status"] == "BROKER_FIELD_MISSING"
        assert r["evidence_status"] == EVIDENCE_REJECTED


def test_incomplete_records_never_count_as_valid_evidence() -> None:
    internal, receipts = _fixture_records(4)
    internal[0]["settled_at_ms"] = None  # campo obrigatorio ausente
    internal[1]["operation_id"] = None  # sem id de operacao -> recibo nao casa; sem trade_id
    internal[1]["id"] = "zz-unmatched"
    receipts[2]["synthetic_or_mock"] = True
    importer = BrokerReceiptImporter()
    for rc in receipts:
        importer.import_receipt(rc, source_origin="UNIT_TEST_SCHEMA_FIXTURE")
    imported = list(importer.records)
    rep = generate_individual_divergence_report(internal, imported).to_dict()
    r0, r1, r2, r3 = rep["records"]
    assert "REQUIRED_FIELD_MISSING" in r0["evidence_rejection_reasons"]
    assert r1["broker_receipt_present"] is False and "BROKER_RECEIPT_MISSING" in r1["evidence_rejection_reasons"]
    assert "SYNTHETIC_OR_MOCK_FLAG" in r2["evidence_rejection_reasons"]
    assert r3["evidence_status"] == EVIDENCE_VALID
    assert rep["valid_evidence_count"] == 1
    # proveniencia do lote invalida invalida todos
    rep2 = generate_individual_divergence_report(internal, imported, batch_provenance_valid=False).to_dict()
    assert rep2["valid_evidence_count"] == 0
    # recibo sem SHA-256 de conteudo
    stripped = [{k: v for k, v in r.items() if k != "content_sha256"} for r in receipts]
    rep3 = generate_individual_divergence_report(internal, stripped).to_dict()
    assert rep3["valid_evidence_count"] == 0
    assert all("SHA256_PROVENANCE_MISSING_OR_INVALID" in r["evidence_rejection_reasons"] for r in rep3["records"])
    # lote marcado sintetico
    rep4 = generate_individual_divergence_report(internal, imported, synthetic_or_mock=True).to_dict()
    assert rep4["valid_evidence_count"] == 0


def test_pipeline_empty_receipts_zero_valid_and_runner_class() -> None:
    internal, _ = _fixture_records(5)
    out = EvidencePipelineRunner(source_origin="UNIT_TEST_SCHEMA_FIXTURE").run(internal, [])
    assert out["valid_evidence_count"] == 0
    assert out["divergence_report"]["n_broker_receipts_matched"] == 0
    assert out["reopening_gate_status"] == STATUS_BLOCKED_AGUARDAR
    assert out["real_orders"] == 0 and out["live_execution_authorized"] is False


@pytest.mark.skipif(not UNION_OBS_PATH.exists(), reason="union_obs.json local audit artifact unavailable")
def test_union_obs_individual_divergence_report_blocked() -> None:
    raw = UNION_OBS_PATH.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == UNION_OBS_SHA256
    records = json.loads(raw)
    out = run_evidence_reconciliation_pipeline(records, [], source_origin="XGLOBAL_OTC_PUBLIC_FEED")
    rep = out["divergence_report"]
    assert rep["n_records"] == 51
    assert rep["n_broker_receipts_matched"] == 0
    assert rep["valid_evidence_count"] == 0 and rep["valid_evidence_fraction"] == "0/51"
    for dim, counts in rep["dimension_status_counts"].items():
        assert counts == {"BROKER_RECEIPT_MISSING": 51}, dim
    assert sum(1 for r in rep["records"] if r["missing_required_fields"]) == 5
    assert all("BROKER_OPERATION_ID_MISSING" in r["evidence_rejection_reasons"] for r in rep["records"])
    assert out["status"] == STATUS_BLOCKED_AGUARDAR
    assert out["reopening_gate_audit_sha256"] == "6a2754a03e390af0bf8d0bbb03039f7d5d4930296cf692f00631fa982ac2ea2f"
    manifest, recon = build_current_xglobal_manifest(records, provenance_sha256_valid=True, holdout_frozen_intact=True)
    assert validate_broker_evidence_manifest(manifest)["status"] == STATUS_BLOCKED_AGUARDAR
    assert evaluate_manifest_with_reopening_gate(manifest, recon)["status"] == STATUS_BLOCKED_AGUARDAR
    assert hashlib.sha256(UNION_OBS_PATH.read_bytes()).hexdigest() == UNION_OBS_SHA256


# =====================================================================
# 127-128 sandbox independente
# =====================================================================


def _quotes(n: int = 6) -> list[dict]:
    return [
        {"symbol": "X", "timestamp_ms": 10_000 + i * 1_000, "bid": 100.0, "ask": 100.2, "sequence_id": i, "received_at_ms": 10_050 + i * 1_000}
        for i in range(n)
    ]


def _ticks(n: int = 5) -> list[dict]:
    return [
        {"symbol": "X", "timestamp_ms": 10_500 + i * 1_000, "price": 100.1, "sequence_id": i, "received_at_ms": 10_550 + i * 1_000}
        for i in range(n)
    ]


def _auth(q, t, **over) -> SandboxAuthorization:
    base = dict(source_id="UNIT_TEST_SCHEMA_FIXTURE", documented_source=True, provenance_sha256=content_sha256(q, t), authorized=True)
    base.update(over)
    return SandboxAuthorization(**base)


def _ing(tmp_path: Path, **kw) -> IndependentSandboxIngestor:
    return IndependentSandboxIngestor(sandbox_root=tmp_path / "sandbox", **kw)


def test_sandbox_clean_fixture_passes_all_six_checks_but_not_evidence(tmp_path: Path) -> None:
    q, t = _quotes(), _ticks()
    rep = _ing(tmp_path).ingest(_auth(q, t), quotes=q, ticks=t).to_dict()
    assert rep["status"] == STATUS_ACCEPTED and rep["accepted"] is True
    assert all(rep["checks"].values())
    assert rep["max_latency_ms"] == 50 and rep["p95_latency_ms"] == 50.0
    assert rep["experimental_evidence_eligible"] is False
    assert rep["real_orders"] == 0 and rep["financial_execution_connected"] is False


def test_sandbox_detects_duplicates(tmp_path: Path) -> None:
    q, t = _quotes(), _ticks()
    q.append(dict(q[2]))
    rep = _ing(tmp_path).ingest(_auth(q, t), quotes=q, ticks=t)
    assert rep.duplicate_count == 1 and rep.status == STATUS_INTEGRITY_FAILED
    assert "DUPLICATES_DETECTED" in rep.rejection_reasons


def test_sandbox_detects_out_of_order(tmp_path: Path) -> None:
    q, t = _quotes(), _ticks()
    q[2], q[3] = q[3], q[2]
    rep = _ing(tmp_path).ingest(_auth(q, t), quotes=q, ticks=t)
    assert rep.out_of_order_count >= 1 and "OUT_OF_ORDER_TIMESTAMPS" in rep.rejection_reasons


def test_sandbox_detects_high_latency(tmp_path: Path) -> None:
    q, t = _quotes(), _ticks()
    t[1]["received_at_ms"] = t[1]["timestamp_ms"] + 9_000
    rep = _ing(tmp_path).ingest(_auth(q, t), quotes=q, ticks=t)
    assert rep.latency_violation_count == 1 and rep.max_latency_ms == 9_000
    assert "LATENCY_THRESHOLD_VIOLATION" in rep.rejection_reasons


def test_sandbox_detects_gaps(tmp_path: Path) -> None:
    q, t = _quotes(), _ticks()
    for r in q[3:]:
        r["timestamp_ms"] += 600_000
        r["received_at_ms"] += 600_000
    rep = _ing(tmp_path).ingest(_auth(q, t), quotes=q, ticks=t)
    assert rep.gap_count >= 1 and rep.max_gap_ms >= 600_000
    assert "GAPS_DETECTED" in rep.rejection_reasons


def test_sandbox_detects_integrity_failures(tmp_path: Path) -> None:
    q, t = _quotes(), _ticks()
    q[0]["bid"] = float("nan")
    q[1]["ask"] = float("inf")
    q[2]["bid"] = -1.0
    q[3]["bid"], q[3]["ask"] = 100.5, 100.1
    t[0]["price"] = 0.0
    rep = _ing(tmp_path).ingest(_auth(q, t), quotes=q, ticks=t)
    reasons = {f["reason"] for f in rep.integrity_failures}
    assert {"NON_FINITE_BID", "NON_FINITE_ASK", "NON_POSITIVE_BID", "CROSSED_OR_LOCKED_BOOK", "NON_POSITIVE_PRICE"} <= reasons
    assert "INTEGRITY_FAILURE" in rep.rejection_reasons
    q2, t2 = _quotes(), _ticks()
    rep2 = _ing(tmp_path).ingest(_auth(q2, t2), quotes=q2, ticks=t2, declared_content_sha256="f" * 64)
    assert any(f["reason"] == "INVALID_OR_MISMATCHED_CONTENT_SHA256" for f in rep2.integrity_failures)


def test_sandbox_detects_quote_tick_inconsistency(tmp_path: Path) -> None:
    q, t = _quotes(), _ticks()
    t[2]["price"] = 101.0  # fora de [bid, ask]
    t_early = {"symbol": "X", "timestamp_ms": 9_000, "price": 100.1, "sequence_id": 99}  # sem cotacao causal
    t.append(t_early)
    rep = _ing(tmp_path).ingest(_auth(q, t), quotes=q, ticks=t)
    assert rep.quote_tick_inconsistency_count == 2
    assert "QUOTE_TICK_INCONSISTENCY" in rep.rejection_reasons


def test_sandbox_uses_causal_quote_not_future_quote(tmp_path: Path) -> None:
    q = _quotes(3)
    # tick logo apos q[0]; cotacao futura q[1] muda de nivel e nao pode ser usada
    q[1]["bid"], q[1]["ask"] = 200.0, 200.2
    q[2]["bid"], q[2]["ask"] = 200.0, 200.2
    t = [{"symbol": "X", "timestamp_ms": q[0]["timestamp_ms"] + 10, "price": 100.1, "sequence_id": 0}]
    rep = _ing(tmp_path).ingest(_auth(q, t), quotes=q, ticks=t)
    assert rep.quote_tick_inconsistency_count == 0


@pytest.mark.parametrize(
    "over,reason",
    [
        ({"authorized": False}, REASON_NOT_AUTHORIZED),
        ({"synthetic_data": True}, REASON_SYNTHETIC),
        ({"financial_execution_connected": True}, REASON_EXECUTION),
        ({"live_collection_enabled": True}, "LIVE_COLLECTION_DISABLED"),
        ({"provenance_sha256": "a" * 64}, REASON_PROVENANCE),
        ({"documented_source": False}, "SANDBOX_SOURCE_UNDOCUMENTED"),
    ],
)
def test_sandbox_rejects_invalid_authorization(tmp_path: Path, over: dict, reason: str) -> None:
    q, t = _quotes(), _ticks()
    rep = _ing(tmp_path).ingest(_auth(q, t, **over), quotes=q, ticks=t)
    assert rep.status == STATUS_REJECTED and reason in rep.rejection_reasons
    assert rep.experimental_evidence_eligible is False


def test_sandbox_rejects_missing_authorization(tmp_path: Path) -> None:
    rep = _ing(tmp_path).ingest(None, quotes=_quotes(), ticks=_ticks())
    assert rep.status == STATUS_REJECTED and "SANDBOX_AUTHORIZATION_MISSING" in rep.rejection_reasons


def test_sandbox_holdout_and_frozen_baseline_isolation(tmp_path: Path) -> None:
    ing = _ing(tmp_path)
    assert ing.check_path(HOLDOUT_PATH) == REASON_HOLDOUT
    assert ing.check_path(UNION_OBS_PATH) == REASON_FROZEN
    assert ing.check_path("/workspace/titan-archive/m1/EURUSD.OTC.csv") == REASON_FROZEN
    assert ing.check_path("/some/other/union_obs.json") == REASON_FROZEN
    for p, reason in ((HOLDOUT_PATH, REASON_HOLDOUT), (UNION_OBS_PATH, REASON_FROZEN)):
        with pytest.raises(PermissionError, match=reason):
            ing.read_sandbox_file(p)
        with pytest.raises(PermissionError, match=reason):
            ing.write_sandbox_file(p, b"x")
    with pytest.raises(PermissionError):
        ing.write_sandbox_file(tmp_path / "outside.json", b"x")
    q, t = _quotes(), _ticks()
    rep = ing.ingest(_auth(q, t), quotes=q, ticks=t, source_paths=[UNION_OBS_PATH])
    assert rep.status == STATUS_REJECTED and REASON_FROZEN in rep.rejection_reasons
    rep2 = ing.ingest(_auth(q, t), quotes=q, ticks=t, source_paths=[HOLDOUT_PATH])
    assert REASON_HOLDOUT in rep2.rejection_reasons
    bad_root = IndependentSandboxIngestor(sandbox_root="/workspace/titan-archive/sandbox")
    assert bad_root.ingest(_auth(q, t), quotes=q, ticks=t).status == STATUS_REJECTED
    with pytest.raises(PermissionError, match=REASON_EXECUTION):
        ing.connect_financial_execution()
    target = tmp_path / "sandbox" / "ok.json"
    assert ing.write_sandbox_file(target, b"{}") == hashlib.sha256(b"{}").hexdigest()
    assert ing.read_sandbox_file(target) == b"{}"


# =====================================================================
# 129-130 anti-leakage, baseline, arquivos protegidos
# =====================================================================


def test_anti_leakage_preserved() -> None:
    rng = np.random.default_rng(121)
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


def test_minimal_profile_label_unchanged() -> None:
    assert EXPERIMENTAL_PROFILE_MINIMAL_FROZEN == "MINIMAL_FROZEN_BASELINE"


def test_reconciler_untouched_contract() -> None:
    internal, receipts = _fixture_records(3)
    before = json.dumps(internal, sort_keys=True)
    SettlementReconciler().reconcile(internal, receipts=[])
    assert json.dumps(internal, sort_keys=True) == before
