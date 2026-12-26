"""Testes automatizados dos Ciclos 81-90: Integridade, Liquidacao, Simplificacao, Calibracao, Abstencao e Resiliencia.

Cobre:
- Ciclo 81: Matriz de proveniencia (7 camadas) e 6 estados explicitos.
- Ciclo 82: Status de documentacao XGlobal e interface abstrata sem conexao ativa.
- Ciclo 83: Todos os 10 casos obrigatorios de importacao de comprovantes.
- Ciclo 84: Reconciliacao temporal e financeira nao-destrutiva (7 divergencias + relatorio).
- Ciclo 85: Classificacao formal dos modulos (5 rotulos) e arquitetura minima calibrada.
- Ciclo 86: Todos os 6 alertas obrigatorios de calibracao.
- Ciclo 87: Todos os 10 gatilhos de abstencao explicavel com SHA-256 auditavel.
- Ciclo 88: Todos os 13 cenarios de falha controlada e resiliencia (fail-closed -> AGUARDAR).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pytest

from app.architecture_registry import (
    MODULE_CLASSIFICATION_LABELS,
    MinimalCalibratedArchitecture,
    extract_minimal_causal_features,
    get_architecture_classification_summary,
)
from app.candles import Candle, check_integrity
from app.engine_pipeline import (
    EXPLAINABLE_ABSTENTION_TRIGGERS,
    build_explainable_abstention_record,
    evaluate_explainable_abstention,
)
from app.settlement_verification import (
    EVIDENCE_LAYERS,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_EXECUTION,
    PROVENANCE_STATES,
    REAL_ORDERS,
    TITAN_RECORDING_AUDIT,
    XGLOBAL_DOCUMENTATION_STATUS,
    BrokerReceiptAdapter,
    BrokerReceiptImporter,
    SettlementReconciler,
    UndocumentedXGlobalPlaceholderAdapter,
    build_provenance_matrix,
    classify_provenance_state,
)
from app.safety import CANDLE_SOURCES
from app.store import Store
from app.stratified_calibration import (
    CALIBRATION_ALERT_CODES,
    CalibrationQualityMonitor,
    evaluate_calibration_alerts,
)
from app.xglobal import parse_ws_message




def _test_only_receipt_attestation(raw_bytes: bytes, source_origin: str) -> bool:
    """Attestacao ficticia exclusiva de teste; nunca representa assinatura da corretora."""
    return source_origin == "synthetic_test_fixture" and bool(raw_bytes)


def _valid_receipt_payload(**overrides) -> dict:
    base = {
        "receipt_id": "RCPT-0001",
        "operation_id": "OP-1001",
        "symbol": "EURUSD.OTC",
        "direction": "COMPRA",
        "timeframe": "5m",
        "execution_time_utc": "2026-12-26T12:00:00+00:00",
        "settlement_time_utc": "2026-12-26T12:05:00+00:00",
        "execution_price": 1.08500,
        "settlement_price": 1.08620,
        "effective_payout": 0.80,
        "official_outcome": "WIN",
    }
    base.update(overrides)
    return base


# =====================================================================
# CICLO 81 — FONTE DE VERDADE E MATRIZ DE PROVENIENCIA
# =====================================================================


def test_cycle81_provenance_matrix_and_six_explicit_states():
    assert len(PROVENANCE_STATES) == 6
    assert len(EVIDENCE_LAYERS) == 7
    assert len(TITAN_RECORDING_AUDIT) == 11

    assert classify_provenance_state(has_broker_receipt=True, broker_receipt_verified=True) == "BROKER_VERIFIED"
    assert classify_provenance_state(has_feed_price=True, has_theoretical_outcome=False) == "FEED_DERIVED"
    assert classify_provenance_state(has_theoretical_outcome=True, has_broker_receipt=False) == "BROKER_RECEIPT_MISSING"
    assert classify_provenance_state(has_conflict=True) == "CONFLICTING_EVIDENCE"
    assert classify_provenance_state(data_corrupted_or_missing=True) == "UNVERIFIABLE"
    assert classify_provenance_state() == "UNVERIFIABLE"

    # Resultado calculado internamente NUNCA pode virar BROKER_VERIFIED sem comprovante
    internal_only = {
        "symbol": "EURUSD.OTC",
        "entry_close": 1.0850,
        "exit_close": 1.0862,
        "result": "WIN",
    }
    mat = build_provenance_matrix(internal_only, broker_receipt=None)
    assert mat["overall_state"] == "BROKER_RECEIPT_MISSING"
    assert mat["is_officially_verified"] is False
    assert mat["internal_presented_as_official"] is False
    assert mat["missing_values_assumed"] is False
    assert mat["layers"]["titan_calculated_outcome"]["is_official_settlement"] is False
    assert mat["layers"]["official_broker_outcome"]["value"] is None


# =====================================================================
# CICLO 82 — DOCUMENTACAO XGLOBAL E INTERFACE ABSTRATA SEM CONEXAO ATIVA
# =====================================================================


def test_cycle82_xglobal_undocumented_and_abstract_adapter_disabled():
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert XGLOBAL_DOCUMENTATION_STATUS["private_trade_api_documented"] is False
    assert XGLOBAL_DOCUMENTATION_STATUS["live_broker_connection_enabled"] is False

    adapter = UndocumentedXGlobalPlaceholderAdapter()
    assert isinstance(adapter, BrokerReceiptAdapter)
    assert adapter.is_documented is False
    assert adapter.live_connection_enabled is False
    with pytest.raises(NotImplementedError, match="XGLOBAL_DOCUMENTATION_MISSING"):
        adapter.fetch_raw_receipts()
    with pytest.raises(NotImplementedError, match="XGLOBAL_DOCUMENTATION_MISSING"):
        adapter.normalize_receipt({})


# =====================================================================
# CICLO 83 — TODOS OS 10 CASOS OBRIGATORIOS DE IMPORTACAO DE COMPROVANTES
# =====================================================================


def test_cycle83_all_10_receipt_import_cases():
    importer = BrokerReceiptImporter(attestation_verifier=_test_only_receipt_attestation)
    ctx = {
        "symbol": "EURUSD.OTC",
        "entry_close": 1.08500,
        "exit_close": 1.08620,
        "result": "WIN",
    }

    # 1. Comprovante valido
    valid_raw = json.dumps(_valid_receipt_payload(), sort_keys=True)
    valid_sha = hashlib.sha256(valid_raw.encode("utf-8")).hexdigest()
    r1 = importer.import_receipt(
        valid_raw,
        source_origin="synthetic_test_fixture",
        expected_sha256=valid_sha,
        expected_context=ctx,
    )
    assert r1["accepted"] is True
    assert r1["status"] == "ACCEPTED"
    assert r1["provenance_state"] == "BROKER_VERIFIED"
    assert importer.verify_content_integrity("RCPT-0001", valid_raw) is True

    # 2. Comprovante incompleto
    incomplete = _valid_receipt_payload()
    del incomplete["settlement_price"]
    r2 = importer.import_receipt(incomplete, source_origin="manual_official_export")
    assert r2["accepted"] is False
    assert r2["status"] == "INCOMPLETE_RECEIPT"

    # 3. Duplicado (preserva registro original)
    r3 = importer.import_receipt(valid_raw, source_origin="manual_official_export")
    assert r3["accepted"] is False
    assert r3["status"] == "DUPLICATE_RECEIPT"
    assert len(importer.records) == 1

    # 4. Timestamps inconsistentes (settlement <= execution e naive sem timezone)
    r4a = importer.import_receipt(
        _valid_receipt_payload(
            receipt_id="RCPT-0004A",
            operation_id="OP-1004A",
            execution_time_utc="2026-12-26T12:05:00+00:00",
            settlement_time_utc="2026-12-26T12:00:00+00:00",
        ),
        source_origin="manual_official_export",
    )
    assert r4a["accepted"] is False
    assert any("INCONSISTENT_TIMESTAMPS" in e for e in r4a["errors"])

    r4b = importer.import_receipt(
        _valid_receipt_payload(
            receipt_id="RCPT-0004B",
            operation_id="OP-1004B",
            execution_time_utc="2026-12-26T12:00:00",
        ),
        source_origin="manual_official_export",
    )
    assert r4b["accepted"] is False
    assert "INVALID_OR_NAIVE_EXECUTION_TIME" in r4b["errors"]

    # 5. Ativo divergente
    r5 = importer.import_receipt(
        _valid_receipt_payload(receipt_id="RCPT-0005", operation_id="OP-1005", symbol="GBPUSD.OTC"),
        source_origin="manual_official_export",
        expected_context=ctx,
    )
    assert r5["accepted"] is False
    assert "MISMATCHED_ASSET" in r5["errors"]

    # 6. Entrada divergente
    r6 = importer.import_receipt(
        _valid_receipt_payload(receipt_id="RCPT-0006", operation_id="OP-1006", execution_price=1.09500),
        source_origin="manual_official_export",
        expected_context=ctx,
    )
    assert r6["accepted"] is False
    assert "MISMATCHED_ENTRY" in r6["errors"]

    # 7. Expiracao divergente
    r7 = importer.import_receipt(
        _valid_receipt_payload(receipt_id="RCPT-0007", operation_id="OP-1007", settlement_price=1.07500),
        source_origin="manual_official_export",
        expected_context=ctx,
    )
    assert r7["accepted"] is False
    assert "MISMATCHED_EXPIRY" in r7["errors"]

    # 8. Resultado conflitante (tanto com contexto interno quanto com recibo ja importado)
    r8a = importer.import_receipt(
        _valid_receipt_payload(receipt_id="RCPT-0008A", operation_id="OP-1008A", official_outcome="LOSS"),
        source_origin="manual_official_export",
        expected_context=ctx,
    )
    assert r8a["accepted"] is False
    assert "CONFLICTING_OUTCOME" in r8a["errors"]

    r8b = importer.import_receipt(
        _valid_receipt_payload(receipt_id="RCPT-0008B", operation_id="OP-1001", official_outcome="LOSS"),
        source_origin="manual_official_export",
    )
    assert r8b["accepted"] is False
    assert r8b["status"] == "CONFLICTING_RECEIPT"

    # 9. Arquivo/conteudo adulterado
    tampered_raw = valid_raw.replace('"WIN"', '"LOSS"')
    r9 = importer.import_receipt(
        tampered_raw,
        source_origin="manual_official_export",
        expected_sha256=valid_sha,
    )
    assert r9["accepted"] is False
    assert r9["status"] == "TAMPERED_CONTENT"
    assert importer.verify_content_integrity("RCPT-0001", tampered_raw) is False

    # 10. Ausencia de comprovante
    r10 = importer.import_receipt(None, source_origin="manual_official_export")
    assert r10["accepted"] is False
    assert r10["status"] == "BROKER_RECEIPT_MISSING"
    assert len(importer.audit_trail) >= 10



def test_cycle91_default_importer_rejects_self_asserted_receipt_even_with_caller_hash():
    importer = BrokerReceiptImporter()
    raw = json.dumps(_valid_receipt_payload(), sort_keys=True)
    caller_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    result = importer.import_receipt(
        raw,
        source_origin="manual_official_export",
        expected_sha256=caller_hash,
    )
    assert result["accepted"] is False
    assert result["status"] == "UNVERIFIABLE_SOURCE"
    assert result["provenance_state"] == "UNVERIFIABLE"
    assert result["errors"] == ["INDEPENDENT_SOURCE_ATTESTATION_MISSING_OR_INVALID"]
    assert importer.records == ()

# =====================================================================
# CICLO 84 — RECONCILIACAO TEMPORAL E FINANCEIRA NAO-DESTRUTIVA
# =====================================================================


def test_cycle84_non_destructive_reconciliation_all_issues():
    base_ms = 1798286400000  # 2026-12-26T12:00:00Z
    internal = [
        {
            "id": "OP-OK",
            "operation_id": "OP-OK",
            "symbol": "EURUSD.OTC",
            "direction": "COMPRA",
            "decided_at_ms": base_ms,
            "due_at_ms": base_ms + 300_000,
            "settled_at_ms": base_ms + 300_500,
            "entry_close": 1.08500,
            "exit_close": 1.08620,
            "payout": 0.80,
            "result": "WIN",
        },
        {
            "id": "OP-PARTIAL",
            "operation_id": "OP-PARTIAL",
            "symbol": "EURUSD.OTC",
            "direction": "COMPRA",
            "decided_at_ms": base_ms,
            "due_at_ms": base_ms + 300_000,
            "settled_at_ms": base_ms + 300_500,
            "entry_close": 1.08500,
            "exit_close": 1.08620,
            "payout": 0.80,
            "result": "WIN",
        },
        {
            "id": "OP-CONFLICT",
            "operation_id": "OP-CONFLICT",
            "symbol": "EURUSD.OTC",
            "direction": "COMPRA",
            "decided_at_ms": base_ms,
            "due_at_ms": base_ms + 300_000,
            "settled_at_ms": base_ms + 300_500,
            "entry_close": 1.08500,
            "exit_close": 1.08620,
            "payout": 0.80,
            "result": "WIN",
        },
        {
            "id": "OP-MISSING",
            "operation_id": "OP-MISSING",
            "symbol": "GBPUSD.OTC",
            "direction": "VENDA",
            "decided_at_ms": base_ms,
            "due_at_ms": base_ms + 300_000,
            "settled_at_ms": base_ms + 300_500,
            "entry_close": 1.26000,
            "exit_close": 1.25900,
            "payout": 0.80,
            "result": "WIN",
        },
        {
            "id": "OP-MISSING",  # duplicidade
            "operation_id": "OP-MISSING",
            "symbol": "GBPUSD.OTC",
            "direction": "VENDA",
            "decided_at_ms": base_ms,
            "due_at_ms": base_ms + 300_000,
            "settled_at_ms": base_ms + 300_500,
            "entry_close": 1.26000,
            "exit_close": 1.25900,
            "payout": 0.80,
            "result": "WIN",
        },
    ]
    snapshot = copy.deepcopy(internal)

    receipts = [
        _valid_receipt_payload(receipt_id="R1", operation_id="OP-OK"),
        _valid_receipt_payload(
            receipt_id="R2",
            operation_id="OP-PARTIAL",
            execution_price=1.08900,  # price divergence
            effective_payout=0.75,    # payout mismatch
            execution_time_utc="2026-12-26T12:00:15+00:00",  # temporal divergence
        ),
        _valid_receipt_payload(
            receipt_id="R3",
            operation_id="OP-CONFLICT",
            direction="VENDA",        # direction divergence
            official_outcome="LOSS",  # outcome conflict
        ),
        _valid_receipt_payload(receipt_id="R-ORPHAN", operation_id="OP-ORPHAN"),
    ]

    rep = SettlementReconciler().reconcile(internal, receipts)
    assert internal == snapshot  # estritamente nao-destrutivo
    assert rep["original_data_mutated"] is False
    assert rep["total_records"] == 5
    assert rep["reconciled_count"] == 1
    assert rep["partially_reconciled_count"] == 1
    assert rep["conflicting_count"] == 2  # OP-CONFLICT + duplicado OP-MISSING
    assert rep["unverified_count"] == 1
    assert rep["orphan_receipts_count"] == 1
    assert rep["verifiable_pct"] == 40.0
    for issue in (
        "PRICE_DIVERGENCE",
        "TEMPORAL_DIVERGENCE",
        "DIRECTION_DIVERGENCE",
        "PAYOUT_MISMATCH",
        "BROKER_RECEIPT_MISSING",
        "DUPLICATE_RECORD",
        "UNRECONCILED_OPERATION",
    ):
        assert rep["issue_counts"][issue] >= 1


# =====================================================================
# CICLO 85 — SIMPLIFICACAO ARQUITETURAL E ANTI-LEAKAGE
# =====================================================================


def test_cycle85_module_classification_and_minimal_architecture():
    summary = get_architecture_classification_summary()
    assert summary["total_modules"] >= 14
    assert summary["all_reversible"] is True
    assert summary["historical_files_deleted"] is False
    assert set(summary["counts_by_label"].keys()) == set(MODULE_CLASSIFICATION_LABELS)

    # Anti-leakage (+25% perturbacao futura nas ultimas 50 barras)
    rng = np.random.default_rng(85)
    c = 100.0 + np.cumsum(rng.normal(0.0, 0.2, size=300))
    o = c + rng.normal(0.0, 0.05, size=300)
    h = np.maximum(o, c) + np.abs(rng.normal(0.0, 0.05, size=300))
    l = np.minimum(o, c) - np.abs(rng.normal(0.0, 0.05, size=300))

    f1 = extract_minimal_causal_features(o, h, l, c)
    o2, h2, l2, c2 = o.copy(), h.copy(), l.copy(), c.copy()
    o2[-50:] *= 1.25
    h2[-50:] *= 1.25
    l2[-50:] *= 1.25
    c2[-50:] *= 1.25
    f2 = extract_minimal_causal_features(o2, h2, l2, c2)
    assert float(np.max(np.abs(f1[:-50] - f2[:-50]))) == 0.0

    # MinimalCalibratedArchitecture fail-closed -> AGUARDAR
    arch = MinimalCalibratedArchitecture()
    out = arch.evaluate_single(
        prob_up_calibrated=0.52,
        ev_lcb=-0.09,
        recent_returns=f1[-30:, 0],
        calibration_reliable=True,
        settlement_verified=False,
    )
    assert out["decision"] == "AGUARDAR"
    assert out["abstain"] is True
    assert out["real_orders"] == 0
    assert out["live_execution"] == "DISABLED"


# =====================================================================
# CICLO 86 — TODOS OS 6 ALERTAS OBRIGATORIOS DE CALIBRACAO
# =====================================================================


def test_cycle86_all_6_calibration_alerts():
    assert len(CALIBRATION_ALERT_CODES) == 6

    # 1. INSUFFICIENT_SAMPLE
    a1 = evaluate_calibration_alerts([0.5, 0.5], [1, 0], min_samples=100)
    assert "INSUFFICIENT_SAMPLE" in a1["alert_codes"]
    assert a1["decision"] == "AGUARDAR"
    assert a1["profitable_edge_implied"] is False

    # 2, 3, 4. CALIBRATION_DRIFT + HIGH_ECE + DEGRADED_BRIER
    bad_p = np.full(200, 0.90)
    bad_y = np.array([0, 1] * 100, dtype=float)
    a2 = evaluate_calibration_alerts(
        bad_p,
        bad_y,
        min_samples=100,
        max_ece=0.03,
        max_brier=0.255,
        baseline_ece=0.01,
        baseline_brier=0.25,
    )
    assert "CALIBRATION_DRIFT" in a2["alert_codes"]
    assert "HIGH_ECE" in a2["alert_codes"]
    assert "DEGRADED_BRIER" in a2["alert_codes"]
    assert a2["decision"] == "AGUARDAR"

    # 5. UNSTABLE_CALIBRATION
    good_p = np.full(200, 0.50)
    good_y = np.array([0, 1] * 100, dtype=float)
    a5 = evaluate_calibration_alerts(
        good_p,
        good_y,
        fold_eces=[0.005, 0.060, 0.010, 0.080],
        max_fold_ece_std=0.015,
    )
    assert "UNSTABLE_CALIBRATION" in a5["alert_codes"]
    assert a5["decision"] == "AGUARDAR"

    # 6. OUT_OF_DOMAIN_DISTRIBUTION via CalibrationQualityMonitor
    mon = CalibrationQualityMonitor(min_samples=50)
    mon.set_baseline(np.linspace(0.45, 0.55, 200), np.array([0, 1] * 100, dtype=float))
    a6 = mon.evaluate(np.linspace(0.80, 0.95, 100), np.array([0, 1] * 50, dtype=float))
    assert "OUT_OF_DOMAIN_DISTRIBUTION" in a6["alert_codes"]
    assert a6["decision"] == "AGUARDAR"
    assert a6["profitable_edge_implied"] is False


# =====================================================================
# CICLO 87 — TODOS OS 10 GATILHOS DE ABSTENCAO EXPLICAVEL + SHA-256
# =====================================================================


def test_cycle87_all_10_explainable_abstention_triggers():
    assert len(EXPLAINABLE_ABSTENTION_TRIGGERS) == 10
    res = evaluate_explainable_abstention(
        timestamp_ms=1798286400000,
        candle_complete=False,
        candle_delay_ms=25_000.0,
        temporal_sequence_valid=False,
        feed_connected=False,
        regime_stable=False,
        calibration_reliable=False,
        settlement_evidence_present=False,
        reference_divergence_bps=12.5,
        ev_lower_bound=-0.10,
        coverage_ratio=0.005,
        ev_vs_coverage_curve=[{"tau": 0.50, "coverage": 1.0, "ev80": -0.10}],
    )
    assert res["decision"] == "AGUARDAR"
    assert res["abstain"] is True
    assert set(res["reason_codes"]) == set(EXPLAINABLE_ABSTENTION_TRIGGERS)
    assert len(res["blocks"]) == 10
    for blk in res["blocks"]:
        assert {"reason_code", "timestamp_ms", "triggering_data", "component", "auditable_record_sha256"} <= set(blk.keys())
        assert len(blk["auditable_record_sha256"]) == 64
    assert res["guardrails"]["REAL_ORDERS"] == 0
    assert res["guardrails"]["LIVE_EXECUTION"] == "DISABLED"


# =====================================================================
# CICLO 88 — TODOS OS 13 CENARIOS DE FALHA CONTROLADA E RESILIENCIA
# =====================================================================


def test_cycle88_all_13_controlled_failure_and_resilience_scenarios(tmp_path: Path):
    ts = 1798286400000

    # 1. Desconexao do feed -> AGUARDAR
    s1 = evaluate_explainable_abstention(timestamp_ms=ts, feed_connected=False, settlement_evidence_present=True, ev_lower_bound=0.05)
    assert s1["decision"] == "AGUARDAR" and "FEED_DISCONNECTED" in s1["reason_codes"]

    # 2. Reconexao (warmup com regime/calibracao ainda nao confiavel) -> AGUARDAR
    s2 = evaluate_explainable_abstention(timestamp_ms=ts, feed_connected=True, regime_stable=False, calibration_reliable=False, settlement_evidence_present=True, ev_lower_bound=0.05)
    assert s2["decision"] == "AGUARDAR" and "UNSTABLE_REGIME" in s2["reason_codes"]

    # 3. Mensagens repetidas (candles com mesmo timestamp) -> integridade detecta
    c_dup = [
        Candle(symbol="EURUSD.OTC", interval="1m", open_time_ms=ts, open=1.0, high=1.1, low=0.9, close=1.05, volume=10.0, source=sorted(CANDLE_SOURCES)[0], received_at_ms=ts + 1000),
        Candle(symbol="EURUSD.OTC", interval="1m", open_time_ms=ts, open=1.0, high=1.1, low=0.9, close=1.05, volume=10.0, source=sorted(CANDLE_SOURCES)[0], received_at_ms=ts + 1000),
    ]
    seq_dup_ok = all(c_dup[i].open_time_ms > c_dup[i - 1].open_time_ms for i in range(1, len(c_dup)))
    assert not seq_dup_ok
    s3 = evaluate_explainable_abstention(timestamp_ms=ts, temporal_sequence_valid=seq_dup_ok, settlement_evidence_present=True, ev_lower_bound=0.05)
    assert s3["decision"] == "AGUARDAR" and "BAD_TEMPORAL_SEQUENCE" in s3["reason_codes"]

    # 4. Mensagens fora de ordem -> integridade falha -> AGUARDAR
    c_ooo = [
        Candle(symbol="EURUSD.OTC", interval="1m", open_time_ms=ts + 60_000, open=1.0, high=1.1, low=0.9, close=1.05, volume=10.0, source=sorted(CANDLE_SOURCES)[0], received_at_ms=ts + 61_000),
        Candle(symbol="EURUSD.OTC", interval="1m", open_time_ms=ts, open=1.0, high=1.1, low=0.9, close=1.05, volume=10.0, source=sorted(CANDLE_SOURCES)[0], received_at_ms=ts + 1000),
    ]
    seq_ooo_ok = all(c_ooo[i].open_time_ms > c_ooo[i - 1].open_time_ms for i in range(1, len(c_ooo)))
    assert not seq_ooo_ok
    s4 = evaluate_explainable_abstention(timestamp_ms=ts, temporal_sequence_valid=seq_ooo_ok, settlement_evidence_present=True, ev_lower_bound=0.05)
    assert s4["decision"] == "AGUARDAR"

    # 5. Candle atrasado -> AGUARDAR
    s5 = evaluate_explainable_abstention(timestamp_ms=ts, candle_delay_ms=15_000.0, max_candle_delay_ms=10_000.0, settlement_evidence_present=True, ev_lower_bound=0.05)
    assert s5["decision"] == "AGUARDAR" and "DELAYED_CANDLE" in s5["reason_codes"]

    # 6. Timestamp ausente no WebSocket -> erro tratado com seguranca
    ws_missing_ts = parse_ws_message(json.dumps({
        "event": "symbol.price.update",
        "payload": {"pair": "EURUSD.OTC", "slot": "otc", "type": "otc", "price": 1.085},
    }))
    assert ws_missing_ts is not None and ws_missing_ts["kind"] in {"error", "ignored"}

    # 7. Preco invalido (NaN, Inf, <=0) -> rejeitado em check_integrity e na arquitetura minima
    for bad_price in (float("nan"), float("inf"), -1.0, 0.0):
        bad_c = check_integrity(Candle(symbol="EURUSD.OTC", interval="1m", open_time_ms=ts, open=1.0, high=1.1, low=0.9, close=bad_price, volume=10.0, source=sorted(CANDLE_SOURCES)[0], received_at_ms=ts + 1000))
        assert not bad_c.integrity_ok
        s7 = evaluate_explainable_abstention(timestamp_ms=ts, candle_complete=bad_c.integrity_ok, settlement_evidence_present=True, ev_lower_bound=0.05)
        assert s7["decision"] == "AGUARDAR"
        assert s7["guardrails"]["REAL_ORDERS"] == 0
    for bad_prob in (float("nan"), float("inf"), -0.1, 1.5):
        out_bad = MinimalCalibratedArchitecture().evaluate_single(prob_up_calibrated=bad_prob, ev_lcb=0.05, recent_returns=np.zeros(10), calibration_reliable=True, settlement_verified=True)
        assert out_bad["decision"] == "AGUARDAR" and out_bad["real_orders"] == 0

    # 8. Candle incompleto -> check_integrity falha + AGUARDAR
    inc_c = check_integrity(Candle(symbol="EURUSD.OTC", interval="1m", open_time_ms=ts, open=1.0, high=1.1, low=0.9, close=1.05, volume=10.0, source=sorted(CANDLE_SOURCES)[0], received_at_ms=ts + 1000), now_ms=ts + 30_000)
    assert not inc_c.integrity_ok
    s8 = evaluate_explainable_abstention(timestamp_ms=ts, candle_complete=inc_c.integrity_ok, settlement_evidence_present=True, ev_lower_bound=0.05)
    assert s8["decision"] == "AGUARDAR" and "INCOMPLETE_CANDLE" in s8["reason_codes"]

    # 9. Divergencia entre fontes -> AGUARDAR
    s9 = evaluate_explainable_abstention(timestamp_ms=ts, reference_divergence_bps=8.0, max_reference_divergence_bps=2.0, settlement_evidence_present=True, ev_lower_bound=0.05)
    assert s9["decision"] == "AGUARDAR" and "REFERENCE_DIVERGENCE" in s9["reason_codes"]

    # 10. Ausencia de comprovante -> AGUARDAR
    s10 = evaluate_explainable_abstention(timestamp_ms=ts, settlement_evidence_present=False, ev_lower_bound=0.05)
    assert s10["decision"] == "AGUARDAR" and "MISSING_SETTLEMENT_EVIDENCE" in s10["reason_codes"]

    # 11. Duplicidade de registro -> detectada na reconciliacao sem sobrescrever
    rec_dup = SettlementReconciler().reconcile([{"id": "DUP1", "entry_close": 1.0, "exit_close": 1.1, "result": "WIN"}] * 2)
    assert rec_dup["issue_counts"]["DUPLICATE_RECORD"] == 1

    # 12. Conflito de liquidacao -> CONFLICTING_EVIDENCE
    imp = BrokerReceiptImporter(attestation_verifier=_test_only_receipt_attestation)
    imp.import_receipt(_valid_receipt_payload(), source_origin="synthetic_test_fixture")
    conf = imp.import_receipt(_valid_receipt_payload(receipt_id="RCPT-0002", official_outcome="LOSS"), source_origin="official_test")
    assert conf["accepted"] is False and conf["provenance_state"] == "CONFLICTING_EVIDENCE"

    # 13. Reinicio do servico em ambiente de teste (Store persistente em SQLite temporario)
    db_file = tmp_path / "titan_resilience_restart.db"
    st1 = Store(str(db_file))
    st1.insert_candle(Candle(symbol="EURUSD.OTC", interval="1m", open_time_ms=ts, open=1.08, high=1.09, low=1.07, close=1.085, volume=1.0, source=sorted(CANDLE_SOURCES)[0], received_at_ms=ts + 1000))
    st1.close()
    st2 = Store(str(db_file))
    reloaded = st2.recent_candles("EURUSD.OTC", "1m", limit=10)
    st2.close()
    assert len(reloaded) == 1
    assert math.isclose(float(reloaded[0]["close"]), 1.085, rel_tol=1e-9)
