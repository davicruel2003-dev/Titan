"""Testes deterministicos dos Ciclos 111-120 - Desbloqueio de Evidencia e Auditoria Shadow.

Cobre:
- Validador offline de evidencia da corretora: cada pre-requisito ausente/invalido bloqueia.
- Manifesto completo valido (fixture de schema, NAO evidencia real de corretora) -> elegivel apenas offline.
- Sensibilidade de breakeven (payout x custo x divergencia de liquidacao).
- MINIMAL_FROZEN_BASELINE pula modulos removidos por padrao.
- Anti-leakage max_diff == 0.0.
- union_obs.json continua BLOCKED_AGUARDAR (skip limpo quando ausente no CI remoto).
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from app.broker_evidence_manifest import (
    LIVE_EXECUTION,
    REAL_ORDERS,
    BrokerEvidenceManifest,
    EffectivePayoutWindow,
    OfficialDocumentationEvidence,
    ReconciledReceiptBatchEvidence,
    audit_union_obs_settlement_sync,
    build_breakeven_sensitivity_matrix,
    build_current_xglobal_manifest,
    evaluate_manifest_with_reopening_gate,
    import_and_reconcile_receipt_batch,
    required_breakeven_win_rate,
    validate_broker_evidence_manifest,
    verify_minimal_frozen_baseline_profile,
)
from app.frontier_signal_investigation import verify_cross_asset_anti_leakage
from app.research_reopening_gate import STATUS_BLOCKED_AGUARDAR, STATUS_ELIGIBLE_OFFLINE_ONLY

UNION_OBS_PATH = Path("/workspace/gb70-audit/union_obs.json")
UNION_OBS_SHA256 = "0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551"

# Fixture de SCHEMA para teste unitario. Nao e documentacao real de corretora e
# nunca e apresentada como tal.
_FIXTURE_DOC_URL = "https://docs.broker-source.org/rules/history-and-settlement"
_FIXTURE_SHA = hashlib.sha256(b"unit-test-schema-fixture-document").hexdigest()


def _fixture_records(n: int, conflict_idx: tuple[int, ...] = ()) -> tuple[list[dict], list[dict]]:
    internal: list[dict] = []
    receipts: list[dict] = []
    base = 1_796_000_000_000
    iso = lambda ms: datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()  # noqa: E731
    for i in range(n):
        dec = base + i * 60_000
        internal.append({
            "id": i, "operation_id": f"OP{i}", "symbol": "EURUSD.OTC", "direction": "COMPRA",
            "decided_at_ms": dec, "due_at_ms": dec + 60_000, "settled_at_ms": dec + 61_000,
            "entry_close": 1.1, "exit_close": 1.2,
            "result": "LOSS" if i in conflict_idx else "WIN", "payout": 0.8,
        })
        receipts.append({
            "receipt_id": f"R{i}", "operation_id": f"OP{i}", "symbol": "EURUSD.OTC", "direction": "COMPRA",
            "timeframe": "1m", "execution_time_utc": iso(dec), "settlement_time_utc": iso(dec + 60_000),
            "execution_price": 1.1, "settlement_price": 1.2, "effective_payout": 0.8, "official_outcome": "WIN",
        })
    return internal, receipts


def _batch(n: int = 30, conflict_idx: tuple[int, ...] = ()) -> tuple[ReconciledReceiptBatchEvidence, dict]:
    internal, receipts = _fixture_records(n, conflict_idx)
    batch, report, _ = import_and_reconcile_receipt_batch(receipts, internal, source_origin="UNIT_TEST_SCHEMA_FIXTURE")
    return batch, report


def _complete_manifest() -> BrokerEvidenceManifest:
    batch, _ = _batch(30)
    return BrokerEvidenceManifest(
        source_name="UNIT_TEST_SCHEMA_FIXTURE",
        official_documentation=OfficialDocumentationEvidence(
            reference_url=_FIXTURE_DOC_URL,
            verified=True,
            covers_historical_feed_rules=True,
            covers_settlement_rules=True,
            content_sha256=_FIXTURE_SHA,
        ),
        receipt_batch=batch,
        payout_window=EffectivePayoutWindow(
            payout_min=0.78,
            payout_max=0.85,
            effective_fee_or_slippage=0.01,
            observed_window_start_ms=1_796_000_000_000,
            observed_window_end_ms=1_796_000_000_000 + 30 * 60_000,
            n_observations=30,
            source_reference="receipt-batch:sha256:" + _FIXTURE_SHA,
            payout_verified=True,
        ),
        provenance_sha256_valid=True,
        holdout_frozen_intact=True,
        synthetic_data_present=False,
    )


def _assert_blocked(res: dict, reason: str) -> None:
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert res["decision"] == "AGUARDAR"
    assert res["evidence_complete"] is False
    assert res["can_reopen_directional_research"] is False
    assert reason in res["blocking_reasons"], res["blocking_reasons"]
    assert res["real_orders"] == 0
    assert res["live_execution_authorized"] is False
    assert res["live_execution_enabled"] is False


# ---------------------------------------------------------------- completo
def test_complete_manifest_passes_offline_only() -> None:
    m = _complete_manifest()
    res = validate_broker_evidence_manifest(m)
    assert res["status"] == STATUS_ELIGIBLE_OFFLINE_ONLY
    assert res["evidence_complete"] is True
    assert res["blocking_reasons"] == []
    assert res["missing_prerequisites"] == []
    assert res["offline_review_only"] is True
    assert res["real_orders"] == REAL_ORDERS == 0
    assert res["live_execution_enabled"] is False
    assert LIVE_EXECUTION == "DISABLED"
    # determinismo
    assert validate_broker_evidence_manifest(m)["audit_sha256"] == res["audit_sha256"]
    # via mapping
    assert validate_broker_evidence_manifest(m.to_dict())["status"] == STATUS_ELIGIBLE_OFFLINE_ONLY
    _, report = _batch(30)
    combined = evaluate_manifest_with_reopening_gate(m, report)
    assert combined["status"] == STATUS_ELIGIBLE_OFFLINE_ONLY
    assert combined["live_execution_authorized"] is False
    assert combined["real_orders"] == 0


def test_capture_metadata_accepted_instead_of_content_sha256() -> None:
    m = _complete_manifest()
    doc = replace(
        m.official_documentation,
        content_sha256=None,
        capture_metadata={"verified": True, "capture_sha256": _FIXTURE_SHA, "captured_at_utc": "2026-12-26T12:00:00+00:00"},
    )
    assert validate_broker_evidence_manifest(replace(m, official_documentation=doc))["evidence_complete"] is True
    bad = replace(doc, capture_metadata={"verified": False, "capture_sha256": _FIXTURE_SHA, "captured_at_utc": "x"})
    _assert_blocked(validate_broker_evidence_manifest(replace(m, official_documentation=bad)), "OFFICIAL_DOCUMENTATION_SHA256_OR_CAPTURE_METADATA_MISSING")


# ---------------------------------------------------------------- (a) documentacao
def test_missing_documentation_blocks() -> None:
    m = _complete_manifest()
    _assert_blocked(validate_broker_evidence_manifest(replace(m, official_documentation=None)), "OFFICIAL_DOCUMENTATION_MISSING")
    _assert_blocked(
        validate_broker_evidence_manifest(replace(m, official_documentation=OfficialDocumentationEvidence())),
        "OFFICIAL_DOCUMENTATION_MISSING",
    )


@pytest.mark.parametrize("url", ["http://docs.broker-source.org/rules", "ftp://docs.broker-source.org/rules", "docs.broker-source.org/rules"])
def test_non_https_documentation_blocks(url: str) -> None:
    m = _complete_manifest()
    doc = replace(m.official_documentation, reference_url=url)
    _assert_blocked(validate_broker_evidence_manifest(replace(m, official_documentation=doc)), "OFFICIAL_DOCUMENTATION_URL_NOT_HTTPS")


@pytest.mark.parametrize("url", [
    "https://example.com/docs",
    "https://localhost/docs",
    "https://broker.invalid/docs",
    "https://docs.broker-source.org/PLACEHOLDER",
    "https://docs.broker-source.org/<your-doc>",
    "https://todo.broker-source.org/docs",
])
def test_placeholder_documentation_blocks(url: str) -> None:
    m = _complete_manifest()
    doc = replace(m.official_documentation, reference_url=url)
    _assert_blocked(
        validate_broker_evidence_manifest(replace(m, official_documentation=doc)),
        "OFFICIAL_DOCUMENTATION_PLACEHOLDER_OR_UNVERIFIABLE_REFERENCE",
    )


def test_unverified_documentation_blocks() -> None:
    m = _complete_manifest()
    doc = replace(m.official_documentation, verified=False)
    _assert_blocked(validate_broker_evidence_manifest(replace(m, official_documentation=doc)), "OFFICIAL_DOCUMENTATION_NOT_VERIFIED")


@pytest.mark.parametrize("hist,settle", [(True, False), (False, True), (False, False)])
def test_documentation_scope_must_cover_history_and_settlement(hist: bool, settle: bool) -> None:
    m = _complete_manifest()
    doc = replace(m.official_documentation, covers_historical_feed_rules=hist, covers_settlement_rules=settle)
    _assert_blocked(
        validate_broker_evidence_manifest(replace(m, official_documentation=doc)),
        "OFFICIAL_DOCUMENTATION_SCOPE_INCOMPLETE_HISTORY_OR_SETTLEMENT",
    )


@pytest.mark.parametrize("sha", [None, "", "abc", "z" * 64])
def test_documentation_without_integrity_proof_blocks(sha) -> None:
    m = _complete_manifest()
    doc = replace(m.official_documentation, content_sha256=sha, capture_metadata=None)
    _assert_blocked(
        validate_broker_evidence_manifest(replace(m, official_documentation=doc)),
        "OFFICIAL_DOCUMENTATION_SHA256_OR_CAPTURE_METADATA_MISSING",
    )


def test_documentation_synthetic_flag_blocks() -> None:
    m = _complete_manifest()
    doc = replace(m.official_documentation, synthetic_or_mock=True)
    _assert_blocked(validate_broker_evidence_manifest(replace(m, official_documentation=doc)), "OFFICIAL_DOCUMENTATION_SYNTHETIC_OR_MOCK_FLAG")


# ---------------------------------------------------------------- (b) recibos
def test_missing_receipt_batch_blocks() -> None:
    m = _complete_manifest()
    _assert_blocked(validate_broker_evidence_manifest(replace(m, receipt_batch=None)), "RECEIPT_BATCH_MISSING")


def test_one_of_one_reconciled_is_rejected() -> None:
    batch, _ = _batch(1)
    assert batch.reconciled_count == 1 and batch.total_evaluated_records == 1
    m = replace(_complete_manifest(), receipt_batch=batch)
    res = validate_broker_evidence_manifest(m)
    _assert_blocked(res, "RECONCILED_RECEIPT_COUNT_BELOW_MINIMUM")


def test_twenty_nine_reconciled_is_rejected_thirty_passes() -> None:
    b29, _ = _batch(29)
    _assert_blocked(validate_broker_evidence_manifest(replace(_complete_manifest(), receipt_batch=b29)), "RECONCILED_RECEIPT_COUNT_BELOW_MINIMUM")
    b30, _ = _batch(30)
    assert validate_broker_evidence_manifest(replace(_complete_manifest(), receipt_batch=b30))["evidence_complete"] is True


def test_min_reconciled_count_cannot_be_lowered_below_30() -> None:
    b1, _ = _batch(1)
    relaxed = replace(b1, min_reconciled_count=1)
    _assert_blocked(validate_broker_evidence_manifest(replace(_complete_manifest(), receipt_batch=relaxed)), "RECEIPT_BATCH_INVALID_COUNTS")


def test_critical_conflict_blocks_even_with_enough_receipts() -> None:
    batch, report = _batch(31, conflict_idx=(5,))
    assert report["conflicting_count"] == 1
    assert batch.critical_conflict_count == 1
    _assert_blocked(validate_broker_evidence_manifest(replace(_complete_manifest(), receipt_batch=batch)), "CRITICAL_SETTLEMENT_CONFLICT_PRESENT")


def test_receipt_batch_not_imported_or_reconciled_blocks() -> None:
    m = _complete_manifest()
    _assert_blocked(
        validate_broker_evidence_manifest(replace(m, receipt_batch=replace(m.receipt_batch, imported_via_broker_receipt_importer=False))),
        "RECEIPT_BATCH_NOT_IMPORTED_VIA_BROKER_RECEIPT_IMPORTER",
    )
    _assert_blocked(
        validate_broker_evidence_manifest(replace(m, receipt_batch=replace(m.receipt_batch, reconciled_via_settlement_reconciler=False))),
        "RECEIPT_BATCH_NOT_RECONCILED_VIA_SETTLEMENT_RECONCILER",
    )


def test_receipt_batch_synthetic_or_mock_blocks() -> None:
    m = _complete_manifest()
    _assert_blocked(
        validate_broker_evidence_manifest(replace(m, receipt_batch=replace(m.receipt_batch, synthetic_or_mock=True))),
        "RECEIPT_BATCH_SYNTHETIC_OR_MOCK_FLAG",
    )


def test_reconciled_rate_below_threshold_blocks() -> None:
    m = _complete_manifest()
    low = replace(m.receipt_batch, reconciled_count=30, total_evaluated_records=100, min_reconciled_rate=0.5)
    _assert_blocked(validate_broker_evidence_manifest(replace(m, receipt_batch=low)), "RECONCILED_RECEIPT_RATE_BELOW_THRESHOLD")


def test_invalid_receipt_counts_block() -> None:
    m = _complete_manifest()
    bad = replace(m.receipt_batch, reconciled_count=40, total_evaluated_records=30)
    _assert_blocked(validate_broker_evidence_manifest(replace(m, receipt_batch=bad)), "RECEIPT_BATCH_INVALID_COUNTS")
    bad2 = replace(m.receipt_batch, reconciled_count=True)
    _assert_blocked(validate_broker_evidence_manifest(replace(m, receipt_batch=bad2)), "RECEIPT_BATCH_INVALID_COUNTS")


# ---------------------------------------------------------------- (c) payout
def test_missing_payout_window_blocks() -> None:
    _assert_blocked(validate_broker_evidence_manifest(replace(_complete_manifest(), payout_window=None)), "EFFECTIVE_PAYOUT_WINDOW_MISSING")


@pytest.mark.parametrize("field", ["payout_min", "payout_max", "effective_fee_or_slippage", "observed_window_start_ms", "observed_window_end_ms"])
def test_incomplete_payout_window_blocks(field: str) -> None:
    m = _complete_manifest()
    win = replace(m.payout_window, **{field: None})
    _assert_blocked(validate_broker_evidence_manifest(replace(m, payout_window=win)), "EFFECTIVE_PAYOUT_WINDOW_INCOMPLETE")


def test_assumed_80_percent_zero_cost_payout_blocks() -> None:
    m = _complete_manifest()
    assumed = EffectivePayoutWindow(
        payout_min=0.80, payout_max=0.80, effective_fee_or_slippage=0.0,
        observed_window_start_ms=1, observed_window_end_ms=2, n_observations=100,
        source_reference="hypothetical", payout_verified=False, assumed_default_payout=True,
    )
    res = validate_broker_evidence_manifest(replace(m, payout_window=assumed))
    _assert_blocked(res, "ASSUMED_PAYOUT_80_ZERO_COST_FORBIDDEN")
    _assert_blocked(res, "EFFECTIVE_PAYOUT_WINDOW_UNVERIFIED")
    implicit = replace(assumed, assumed_default_payout=False)
    _assert_blocked(validate_broker_evidence_manifest(replace(m, payout_window=implicit)), "ASSUMED_PAYOUT_80_ZERO_COST_FORBIDDEN")


def test_payout_observations_below_minimum_blocks() -> None:
    m = _complete_manifest()
    _assert_blocked(validate_broker_evidence_manifest(replace(m, payout_window=replace(m.payout_window, n_observations=29))), "PAYOUT_OBSERVATIONS_BELOW_MINIMUM")


@pytest.mark.parametrize("src", [None, "", "placeholder", "http://docs.broker-source.org/payout"])
def test_payout_source_reference_invalid_blocks(src) -> None:
    m = _complete_manifest()
    _assert_blocked(
        validate_broker_evidence_manifest(replace(m, payout_window=replace(m.payout_window, source_reference=src))),
        "PAYOUT_SOURCE_REFERENCE_MISSING_OR_UNVERIFIABLE",
    )


def test_payout_window_invalid_range_or_window_blocks() -> None:
    m = _complete_manifest()
    _assert_blocked(validate_broker_evidence_manifest(replace(m, payout_window=replace(m.payout_window, payout_min=0.9, payout_max=0.8))), "PAYOUT_RANGE_INVALID")
    _assert_blocked(validate_broker_evidence_manifest(replace(m, payout_window=replace(m.payout_window, effective_fee_or_slippage=-0.01))), "PAYOUT_RANGE_INVALID")
    w = m.payout_window
    _assert_blocked(
        validate_broker_evidence_manifest(replace(m, payout_window=replace(w, observed_window_end_ms=w.observed_window_start_ms))),
        "PAYOUT_OBSERVATION_WINDOW_INVALID",
    )


# ---------------------------------------------------------------- (d) integridade
def test_broken_provenance_holdout_or_synthetic_blocks() -> None:
    m = _complete_manifest()
    _assert_blocked(validate_broker_evidence_manifest(replace(m, provenance_sha256_valid=False)), "PROVENANCE_SHA256_INVALID")
    _assert_blocked(validate_broker_evidence_manifest(replace(m, holdout_frozen_intact=False)), "HOLDOUT_INTEGRITY_COMPROMISED")
    _assert_blocked(validate_broker_evidence_manifest(replace(m, synthetic_data_present=True)), "SYNTHETIC_DATA_PROHIBITED")


def test_invalid_manifest_input_blocks() -> None:
    _assert_blocked(validate_broker_evidence_manifest({"source_name": ""}), "INVALID_MANIFEST_INPUT")
    res = validate_broker_evidence_manifest("not a manifest")  # type: ignore[arg-type]
    assert res["status"] == STATUS_BLOCKED_AGUARDAR


def test_multiple_missing_items_are_all_reported() -> None:
    m = BrokerEvidenceManifest(source_name="EMPTY")
    res = validate_broker_evidence_manifest(m)
    assert set(res["missing_prerequisites"]) == {
        "a_official_documentation", "b_reconciled_receipt_batch", "c_effective_payout_window", "d_provenance_holdout_no_synthetic",
    }


# ---------------------------------------------------------------- sensibilidade
def test_breakeven_zero_cost_80_is_55_5556_percent() -> None:
    assert required_breakeven_win_rate(0.80) == pytest.approx(1.0 / 1.8, abs=1e-15)
    assert round(required_breakeven_win_rate(0.80, 0.0, 0.0), 6) == 0.555556


def test_breakeven_monotonicity() -> None:
    payouts = [0.70, 0.75, 0.80, 0.82, 0.85]
    costs = [0.0, 0.01, 0.02, 0.03]
    divs = [0.0, 0.01, 0.02, 0.05, 0.10]
    for c in costs:
        for d in divs:
            vals = [required_breakeven_win_rate(p, c, d) for p in payouts]
            assert all(a > b for a, b in zip(vals, vals[1:]))
    for p in payouts:
        for d in divs:
            vals = [required_breakeven_win_rate(p, c, d) for c in costs]
            assert all(a < b for a, b in zip(vals, vals[1:]))
        for c in costs:
            vals = [required_breakeven_win_rate(p, c, d) for d in divs]
            assert all(a < b for a, b in zip(vals, vals[1:]))
    assert required_breakeven_win_rate(0.80, 0.0, 1.0) is None


@pytest.mark.parametrize("p,c,d", [(0.0, 0, 0), (2.5, 0, 0), (0.8, -0.1, 0), (0.8, 0, 1.5), (0.8, 1.0, 0)])
def test_breakeven_rejects_invalid_inputs(p, c, d) -> None:
    with pytest.raises(ValueError):
        required_breakeven_win_rate(p, c, d)


def test_sensitivity_matrix_against_observed_large_sample() -> None:
    observed = {"best_large_sample": 0.519716}
    m = build_breakeven_sensitivity_matrix(observed_win_rates=observed, observed_sync_divergence=1.0)
    assert m["n_cells"] == 5 * 4 * 6
    assert m["cells_reached_by_best_observed"] == 0
    hist = [r for r in m["rows"] if r["observed_historical_sync_divergence"]]
    assert len(hist) == 20 and all(r["required_win_rate"] is None for r in hist)
    base = [r for r in m["rows"] if r["payout"] == 0.8 and r["cost"] == 0.0 and r["divergence"] == 0.0][0]
    assert base["required_win_rate"] == 0.555556
    assert base["gap_best_observed_minus_required"] < 0


# ---------------------------------------------------------------- perfil / leakage / baseline
def test_minimal_frozen_baseline_skips_removed_modules_by_default() -> None:
    res = verify_minimal_frozen_baseline_profile()
    assert res["passed"] is True
    assert res["default_profile"] == "MINIMAL_FROZEN_BASELINE"
    assert res["legacy_profile_opt_in"] == "LEGACY_FULL_NOT_FOR_CERTIFICATION"
    assert len(res["removed_modules"]) >= 1
    assert not set(res["removed_modules"]) & set(res["default_active_modules"])


def test_anti_leakage_cross_asset_future_perturbation_zero_diff() -> None:
    rng = np.random.default_rng(111)
    n = 800
    ts = 1_790_000_000_000 + np.arange(n, dtype=np.int64) * 60_000
    closes = {s: 100.0 + np.cumsum(rng.normal(0, 0.1, n)) for s in ("EURUSD.OTC", "GBPUSD.OTC", "BTCUSDT.OTC")}
    res = verify_cross_asset_anti_leakage(
        target_symbol="EURUSD.OTC", timestamps_ms=ts, close_by_symbol=closes,
        high_by_symbol={s: v + 0.05 for s, v in closes.items()},
        low_by_symbol={s: v - 0.05 for s, v in closes.items()},
        lag_k=1, interval_ms=60_000, perturb_tail=100, perturb_factor=1.25,
    )
    assert res["max_diff"] == 0.0
    assert res["anti_leakage_passed"] is True


def test_union_obs_sync_audit_counts() -> None:
    recs = [
        {"decided_at_ms": 1000, "bucket_ms": 0, "due_at_ms": 61_000, "timeframe": "1m", "trade_id": None},
        {"decided_at_ms": 60_000, "bucket_ms": 60_000, "due_at_ms": 120_000, "timeframe": "1m", "trade_id": None},
    ]
    out = audit_union_obs_settlement_sync(recs)
    assert out["mid_candle_entries"] == 1
    assert out["due_at_misaligned"] == 1


@pytest.mark.skipif(not UNION_OBS_PATH.exists(), reason="union_obs.json local audit artifact unavailable")
def test_current_xglobal_baseline_manifest_blocked_aguardar() -> None:
    raw = UNION_OBS_PATH.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == UNION_OBS_SHA256
    records = json.loads(raw)
    manifest, report = build_current_xglobal_manifest(records, provenance_sha256_valid=True, holdout_frozen_intact=True)
    res = validate_broker_evidence_manifest(manifest)
    assert res["status"] == STATUS_BLOCKED_AGUARDAR
    assert res["decision"] == "AGUARDAR"
    assert set(res["missing_prerequisites"]) == {"a_official_documentation", "b_reconciled_receipt_batch", "c_effective_payout_window"}
    for reason in (
        "OFFICIAL_DOCUMENTATION_MISSING",
        "RECONCILED_RECEIPT_COUNT_BELOW_MINIMUM",
        "RECONCILED_RECEIPT_RATE_BELOW_THRESHOLD",
        "EFFECTIVE_PAYOUT_WINDOW_UNVERIFIED",
        "ASSUMED_PAYOUT_80_ZERO_COST_FORBIDDEN",
    ):
        assert reason in res["blocking_reasons"]
    assert report["total_records"] == 51
    assert report["reconciled_count"] == 0
    combined = evaluate_manifest_with_reopening_gate(manifest, report)
    assert combined["status"] == STATUS_BLOCKED_AGUARDAR
    assert combined["reopening_gate"]["audit_sha256"] == "6a2754a03e390af0bf8d0bbb03039f7d5d4930296cf692f00631fa982ac2ea2f"
    sync = audit_union_obs_settlement_sync(records)
    assert sync["mid_candle_entries"] == 51 and sync["n_records"] == 51
    assert hashlib.sha256(UNION_OBS_PATH.read_bytes()).hexdigest() == UNION_OBS_SHA256
