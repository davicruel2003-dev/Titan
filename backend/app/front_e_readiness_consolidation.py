"""TITAN VISION AI — Front E: Consolidated Audit, Provenance Hardening & Prospective Readiness.

Consolidates Fronts B, C, and D without reimplementing existing modules:
1. Cross-contract consolidated audit of Fronts B, C, D + XGlobal 8-doc taxonomy cross-mapping.
2. Hardened 1:1 reconciliation wrapper requiring verifiable SHA-256 provenance and rejecting
   simulated/demo/unit-test-fixture records.
3. Deterministic JSONL export/reload + SHA-256 chain & strict anti-lookahead verification for
   Front D's ProspectiveValidationLedger, plus objective prospective entry-criteria gate.

All safety guardrails remain strictly locked:
- REAL_ORDERS = 0
- LIVE_EXECUTION = "DISABLED"
- HOLDOUT = "FROZEN_AND_UNTOUCHED"
- LIVE_COLLECTION_ENABLED = False
- LIVE_BROKER_CONNECTION_ENABLED = False
- SYNTHETIC_DATA = "PROHIBITED"
- MARTINGALE = "1.0x_HARD_BLOCKED"
- OPERATIONAL_DECISION = "AGUARDAR"
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import time
from typing import Any, Mapping, Sequence

from .broker_evidence_manifest import (
    MIN_RECONCILED_RECEIPTS,
    verify_minimal_frozen_baseline_profile,
)
from .evidence_acquisition_protocol import (
    DOCUMENT_TITLES_PT,
    REQUIRED_DOCUMENT_IDS,
)
from .front_b_predictive_intelligence import (
    DECISION_ABSTAIN as FRONT_B_DECISION,
    SUPPORTED_TIMEFRAMES,
)
from .front_c_edge_discovery import (
    LIVE_BROKER_CONNECTION_ENABLED as FRONT_C_LIVE_BROKER,
    LIVE_COLLECTION_ENABLED as FRONT_C_LIVE_COLLECTION,
)
from .front_d_evidence_infrastructure import (
    BREAKEVEN_WR_AT_80,
    DEFAULT_PAYOUT,
    GENESIS_HASH,
    HOLDOUT as FRONT_D_HOLDOUT,
    LIVE_BROKER_CONNECTION_ENABLED as FRONT_D_LIVE_BROKER,
    LIVE_COLLECTION_ENABLED as FRONT_D_LIVE_COLLECTION,
    LIVE_EXECUTION as FRONT_D_LIVE_EXECUTION,
    MARTINGALE as FRONT_D_MARTINGALE,
    OPERATIONAL_DECISION as FRONT_D_DECISION,
    REAL_ORDERS as FRONT_D_REAL_ORDERS,
    SYNTHETIC_DATA as FRONT_D_SYNTHETIC_DATA,
    XGLOBAL_TECHNICAL_REQUIREMENTS,
    OfficialBrokerReceipt,
    ProspectiveLedgerEntry,
    ProspectiveValidationLedger,
    TitanSignalRecord,
    _compute_ledger_entry_hash,
    _is_valid_sha256,
    build_xglobal_technical_matrix,
    reconcile_signals_and_receipts,
    run_offline_neon_staging_harness,
)
from .prospective_validation_protocol import DEV_CUTOFF_MS

# ---------------------------------------------------------------------------
# Hard-locked Front E Governance Guardrails
# ---------------------------------------------------------------------------

FRONT_E_MODE: str = "OFFLINE_READINESS_CONSOLIDATION_ONLY"
REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
HOLDOUT: str = "FROZEN_AND_UNTOUCHED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
OPERATIONAL_DECISION: str = "AGUARDAR"

FORBIDDEN_PROVENANCE_TOKENS: tuple[str, ...] = (
    "SYNTHETIC",
    "SIMULATED",
    "DEMO",
    "MOCK",
    "PAPER",
    "ESTIMATED",
    "PLACEHOLDER",
    "UNIT_TEST",
    "FIXTURE",
    "FAKE",
)

# Exact inventory of the 8 tests skipped on remote CI due to local-only evidence artifacts
CI_SKIPPED_LOCAL_ARTIFACT_TESTS: tuple[dict[str, str], ...] = (
    {
        "file": "backend/tests/test_front_c_edge_discovery.py",
        "test": "test_real_union_losses_audit_read_only",
        "artifact": "/workspace/gb70-audit/union_obs.json",
        "category": "LOCAL_UNION_OBS_EVIDENCE",
    },
    {
        "file": "backend/tests/test_front_c_edge_discovery.py",
        "test": "test_real_archive_front_c_smoke_integration",
        "artifact": "/workspace/titan-archive/m1",
        "category": "LOCAL_M1_ARCHIVE_OHLCV",
    },
    {
        "file": "backend/tests/test_final_master_conclusion_audit.py",
        "test": "test_phase7_local_union_obs_remains_blocked_aguardar",
        "artifact": "/workspace/gb70-audit/union_obs.json",
        "category": "LOCAL_UNION_OBS_EVIDENCE",
    },
    {
        "file": "backend/tests/test_cycle131_140_evidence_acquisition_readiness.py",
        "test": "test_union_obs_gate_and_document_protocol_blocked",
        "artifact": "/workspace/gb70-audit/union_obs.json",
        "category": "LOCAL_UNION_OBS_EVIDENCE",
    },
    {
        "file": "backend/tests/test_cycle121_130_source_qualification_and_sandbox.py",
        "test": "test_union_obs_individual_divergence_report_blocked",
        "artifact": "/workspace/gb70-audit/union_obs.json",
        "category": "LOCAL_UNION_OBS_EVIDENCE",
    },
    {
        "file": "backend/tests/test_cycle111_120_evidence_unblock.py",
        "test": "test_current_xglobal_baseline_manifest_blocked_aguardar",
        "artifact": "/workspace/gb70-audit/union_obs.json",
        "category": "LOCAL_UNION_OBS_EVIDENCE",
    },
    {
        "file": "backend/tests/test_cycle101_110_frontier_signal_investigation.py",
        "test": "test_reopening_gate_on_union_obs_remains_blocked_aguardar",
        "artifact": "/workspace/gb70-audit/union_obs.json",
        "category": "LOCAL_UNION_OBS_EVIDENCE",
    },
    {
        "file": "backend/tests/test_cycle91_100_baseline_freeze_reopening_gate.py",
        "test": "test_hardening_union_obs_baseline_remains_blocked",
        "artifact": "/workspace/gb70-audit/union_obs.json",
        "category": "LOCAL_UNION_OBS_EVIDENCE",
    },
)

# Explicit cross-mapping between evidence_acquisition_protocol.REQUIRED_DOCUMENT_IDS (8)
# and front_d_evidence_infrastructure.XGLOBAL_TECHNICAL_REQUIREMENTS (8)
XGLOBAL_CROSS_CONTRACT_MAP: tuple[dict[str, Any], ...] = (
    {
        "evidence_protocol_doc_id": "official_price_history",
        "front_d_requirement_ids": ("api_technical_documentation", "quotes_ticks_and_bid_ask_availability"),
    },
    {
        "evidence_protocol_doc_id": "expiration_rules",
        "front_d_requirement_ids": ("quotes_ticks_and_bid_ask_availability", "payout_costs_and_settlement_rules"),
    },
    {
        "evidence_protocol_doc_id": "settlement_rules",
        "front_d_requirement_ids": ("official_open_and_settlement_prices", "payout_costs_and_settlement_rules"),
    },
    {
        "evidence_protocol_doc_id": "operation_identifiers",
        "front_d_requirement_ids": ("api_token_specification", "official_broker_operation_id"),
    },
    {
        "evidence_protocol_doc_id": "entry_and_settlement_timestamps",
        "front_d_requirement_ids": ("operation_record_format",),
    },
    {
        "evidence_protocol_doc_id": "payout_history",
        "front_d_requirement_ids": ("payout_costs_and_settlement_rules",),
    },
    {
        "evidence_protocol_doc_id": "costs_and_fees",
        "front_d_requirement_ids": ("payout_costs_and_settlement_rules",),
    },
    {
        "evidence_protocol_doc_id": "divergence_policy",
        "front_d_requirement_ids": ("authorized_endpoints_and_methods",),
    },
)


def guardrails_snapshot() -> dict[str, Any]:
    """Return all hard-locked Front E safety guardrails."""
    return {
        "FRONT_E_MODE": FRONT_E_MODE,
        "REAL_ORDERS": REAL_ORDERS,
        "LIVE_EXECUTION": LIVE_EXECUTION,
        "HOLDOUT": HOLDOUT,
        "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
        "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
        "SYNTHETIC_DATA": SYNTHETIC_DATA,
        "MARTINGALE": MARTINGALE,
        "OPERATIONAL_DECISION": OPERATIONAL_DECISION,
    }


def _contains_forbidden_provenance_token(value: str) -> bool:
    upper = (value or "").strip().upper()
    if not upper:
        return True
    return any(tok in upper for tok in FORBIDDEN_PROVENANCE_TOKENS)


# ---------------------------------------------------------------------------
# Pillar 1: Cross-Contract Consolidated Audit of Fronts B, C, and D
# ---------------------------------------------------------------------------


def run_consolidated_fronts_b_c_d_audit() -> dict[str, Any]:
    """Audit Fronts B, C, and D contracts, cross-taxonomy alignment, and PR integration risks."""
    minimal_baseline = verify_minimal_frozen_baseline_profile()
    xglobal_matrix = build_xglobal_technical_matrix()

    # Verify cross-contract guardrails consistency across Fronts B, C, D, E
    guardrails_aligned = (
        FRONT_B_DECISION == "ABSTAIN_AGUARDAR"
        and FRONT_C_LIVE_COLLECTION is False
        and FRONT_C_LIVE_BROKER is False
        and FRONT_D_REAL_ORDERS == 0
        and FRONT_D_LIVE_EXECUTION == "DISABLED"
        and FRONT_D_HOLDOUT == "FROZEN_AND_UNTOUCHED"
        and FRONT_D_LIVE_COLLECTION is False
        and FRONT_D_LIVE_BROKER is False
        and FRONT_D_SYNTHETIC_DATA == "PROHIBITED"
        and FRONT_D_MARTINGALE == "1.0x_HARD_BLOCKED"
        and FRONT_D_DECISION == "AGUARDAR"
    )

    # Detect taxonomy asymmetry between evidence_acquisition_protocol (8) and Front D XGlobal (8)
    front_d_refs = [r["evidence_protocol_ref"] for r in XGLOBAL_TECHNICAL_REQUIREMENTS]
    missing_direct_refs = sorted(set(REQUIRED_DOCUMENT_IDS) - set(front_d_refs))
    duplicate_direct_refs = sorted(
        {ref for ref in front_d_refs if front_d_refs.count(ref) > 1}
    )

    # Verify that XGLOBAL_CROSS_CONTRACT_MAP covers 100% of both 8-item sets
    mapped_protocol_ids = {m["evidence_protocol_doc_id"] for m in XGLOBAL_CROSS_CONTRACT_MAP}
    mapped_front_d_ids = {
        fid for m in XGLOBAL_CROSS_CONTRACT_MAP for fid in m["front_d_requirement_ids"]
    }
    all_front_d_ids = {r["id"] for r in XGLOBAL_TECHNICAL_REQUIREMENTS}
    cross_map_complete = (
        mapped_protocol_ids == set(REQUIRED_DOCUMENT_IDS)
        and mapped_front_d_ids == all_front_d_ids
    )

    components = [
        {
            "front": "FRONT_B",
            "pr": "#74",
            "commit": "a7e7d8a",
            "component": "UncertaintyCalibrator, CausalLossRegimeDetector, SelectiveAbstentionGate",
            "status": "CONCLUÍDO",
            "notes": "0/231 hipóteses com EV_LCB_95 > 0 (M1/M5/M15); decisão AGUARDAR preservada.",
        },
        {
            "front": "FRONT_C",
            "pr": "#75",
            "commit": "5d4aa72",
            "component": "Microstructure gap audit, 10-engine OOS screening, LOSS diagnosis & ingestion contracts",
            "status": "CONCLUÍDO",
            "notes": "0/21 hipóteses com EV_LCB_95 > 0; 0/10 motores promovidos; 25 LOSS reais 100% pré-vetados.",
        },
        {
            "front": "FRONT_D",
            "pr": "#76",
            "commit": "05c7150",
            "component": "XGlobal 8-req matrix, 1:1 reconciliation, L2/provenance microstructure, offline Neon harness, SHA-256 ledger",
            "status": "CONCLUÍDO",
            "notes": "7/7 propriedades Neon offline aprovadas; 0/8 docs XGlobal; 0/30 recibos oficiais.",
        },
        {
            "front": "FRONT_E",
            "pr": "DRAFT_CURRENT",
            "commit": "HEAD",
            "component": "Cross-contract audit, provenance-hardened 1:1 reconciliation, JSONL ledger & CI companion fixtures",
            "status": "CONCLUÍDO",
            "notes": "Sem reimplementação; 8 testes ignorados no CI mapeados + fixtures companheiras reproduzíveis.",
        },
        {
            "front": "EXTERNAL",
            "pr": "N/A",
            "commit": "N/A",
            "component": "Pacote oficial XGlobal (8 documentos + >= 30 recibos oficiais com broker_operation_id)",
            "status": "PENDENTE EXTERNO",
            "notes": "Depende de envio manual pelo usuário e resposta oficial da XGlobal (0/8 e 0/30).",
        },
        {
            "front": "EXTERNAL",
            "pr": "N/A",
            "commit": "N/A",
            "component": "Fonte licenciada de microestrutura real (ticks, bid/ask, spread, profundidade, latência)",
            "status": "PENDENTE EXTERNO",
            "notes": "Dados convencionais não substituem preço de liquidação OTC da XGlobal.",
        },
        {
            "front": "HUMAN_AUTH",
            "pr": "N/A",
            "commit": "N/A",
            "component": "Provisionamento de banco Neon Staging isolado + inclusão de psycopg[binary]",
            "status": "EXIGE AUTORIZAÇÃO HUMANA",
            "notes": "staging_validated=False; proibida conexão ou alteração de credenciais sem aprovação explícita.",
        },
        {
            "front": "HUMAN_AUTH",
            "pr": "N/A",
            "commit": "N/A",
            "component": "Início da coleta prospectiva independente pós-DEV_CUTOFF_MS",
            "status": "EXIGE AUTORIZAÇÃO HUMANA",
            "notes": "Bloqueado até cumprimento integral dos 6 critérios objetivos de entrada.",
        },
    ]

    integration_risks = [
        {
            "id": "RISK_SEQUENTIAL_PR_STACK",
            "severity": "MEDIUM",
            "description": "PRs #73 -> #74 -> #75 -> #76 -> Front E formam pilha sequencial de branches DRAFT; merge fora de ordem geraria conflitos em .github/workflows/validacao-integrada.yml.",
            "mitigation": "Manter todas em DRAFT até revisão humana e realizar merge estritamente na ordem da cadeia ou squash controlado.",
        },
        {
            "id": "RISK_XGLOBAL_TAXONOMY_ASYMMETRY",
            "severity": "LOW",
            "description": f"Assimetria direta de referência 1:1 entre evidence_acquisition_protocol (8 docs) e Front D (8 requisitos técnicos): missing_direct_refs={missing_direct_refs}, duplicate_direct_refs={duplicate_direct_refs}.",
            "mitigation": "Resolvido na Frente E via XGLOBAL_CROSS_CONTRACT_MAP com cobertura 100% bidirecional sem alterar contratos anteriores.",
        },
        {
            "id": "RISK_CI_8_LOCAL_ARTIFACT_SKIPS",
            "severity": "LOW",
            "description": "8 testes reais dependem de /workspace/gb70-audit/union_obs.json (7 testes) e /workspace/titan-archive/m1 (1 teste), sendo ignorados no runner remoto do GitHub Actions.",
            "mitigation": "Preservar intactos os 8 testes de evidência real e adicionar testes companheiros com fixtures sintéticas explicitamente marcadas para cobertura 100% da lógica no CI remoto.",
        },
    ]

    return {
        "audit_version": "front_e_v1",
        "guardrails_aligned": guardrails_aligned,
        "minimal_frozen_baseline_passed": bool(minimal_baseline.get("passed", False)),
        "xglobal_progress": xglobal_matrix["progress_label"],
        "cross_contract_taxonomy": {
            "evidence_protocol_count": len(REQUIRED_DOCUMENT_IDS),
            "front_d_requirements_count": len(XGLOBAL_TECHNICAL_REQUIREMENTS),
            "missing_direct_refs_in_front_d": missing_direct_refs,
            "duplicate_direct_refs_in_front_d": duplicate_direct_refs,
            "cross_map_complete": cross_map_complete,
            "mapping": [
                {
                    "evidence_protocol_doc_id": m["evidence_protocol_doc_id"],
                    "title_pt": DOCUMENT_TITLES_PT[m["evidence_protocol_doc_id"]],
                    "front_d_requirement_ids": list(m["front_d_requirement_ids"]),
                }
                for m in XGLOBAL_CROSS_CONTRACT_MAP
            ],
        },
        "ci_skipped_local_tests_count": len(CI_SKIPPED_LOCAL_ARTIFACT_TESTS),
        "ci_skipped_local_tests": [dict(t) for t in CI_SKIPPED_LOCAL_ARTIFACT_TESTS],
        "components": components,
        "integration_risks": integration_risks,
        "operational_decision": OPERATIONAL_DECISION,
    }


# ---------------------------------------------------------------------------
# Pillar 2: Hardened 1:1 Reconciliation with Verifiable Provenance
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReceiptProvenance:
    """Cryptographic provenance record binding an official receipt to its source export."""

    broker_operation_id: str
    official_channel: str
    origin_label: str
    receipt_sha256: str
    source_file_sha256: str
    captured_at_ms: int
    is_simulated: bool = False


def validate_receipt_provenance(provenance: ReceiptProvenance | None) -> list[str]:
    """Fail-closed verification of receipt cryptographic provenance."""
    if provenance is None:
        return ["MISSING_RECEIPT_PROVENANCE"]
    reasons: list[str] = []
    if not isinstance(provenance.broker_operation_id, str) or not provenance.broker_operation_id.strip():
        reasons.append("MISSING_PROVENANCE_BROKER_OPERATION_ID")
    if not isinstance(provenance.official_channel, str) or not provenance.official_channel.strip():
        reasons.append("MISSING_OFFICIAL_CHANNEL")
    if provenance.is_simulated or _contains_forbidden_provenance_token(provenance.origin_label):
        reasons.append("SIMULATED_OR_DEMO_PROVENANCE_FORBIDDEN")
    if _contains_forbidden_provenance_token(provenance.official_channel):
        reasons.append("FORBIDDEN_CHANNEL_ORIGIN")
    if not _is_valid_sha256(provenance.receipt_sha256):
        reasons.append("INVALID_RECEIPT_SHA256")
    if not _is_valid_sha256(provenance.source_file_sha256):
        reasons.append("INVALID_SOURCE_FILE_SHA256")
    if not isinstance(provenance.captured_at_ms, int) or provenance.captured_at_ms <= 0:
        reasons.append("INVALID_PROVENANCE_CAPTURE_TIMESTAMP")
    return reasons


def reconcile_with_verifiable_provenance(
    *,
    signals: Sequence[TitanSignalRecord],
    receipts: Sequence[OfficialBrokerReceipt],
    provenances: Mapping[str, ReceiptProvenance],
    max_time_diff_ms: int = 5_000,
    max_price_rel_diff: float = 0.005,
    min_reconciled_target: int = MIN_RECONCILED_RECEIPTS,
) -> dict[str, Any]:
    """Wrap Front D 1:1 reconciliation with mandatory cryptographic provenance checks."""
    base = reconcile_signals_and_receipts(
        signals=signals,
        receipts=receipts,
        max_time_diff_ms=max_time_diff_ms,
        max_price_rel_diff=max_price_rel_diff,
        min_reconciled_target=min_reconciled_target,
    )

    provenance_verified_count = 0
    provenance_rejected_count = 0
    provenance_anomalies: list[dict[str, Any]] = []

    for item in base["items"]:
        if item["status"] != "RECONCILED_1TO1":
            continue
        op_id = item["broker_operation_id"]
        prov = provenances.get(op_id) if op_id else None
        reasons = validate_receipt_provenance(prov)
        if prov is not None and op_id and prov.broker_operation_id != op_id:
            reasons.append("PROVENANCE_BROKER_ID_MISMATCH")
        if reasons:
            provenance_rejected_count += 1
            provenance_anomalies.append(
                {
                    "signal_id": item["signal_id"],
                    "broker_operation_id": op_id,
                    "reasons": reasons,
                }
            )
        else:
            provenance_verified_count += 1

    hardened_gate_passed = (
        bool(base["readiness_gate_passed"])
        and provenance_rejected_count == 0
        and provenance_verified_count >= min_reconciled_target
    )

    return {
        "reconciliation_base": base,
        "provenance_verified_count": provenance_verified_count,
        "provenance_rejected_count": provenance_rejected_count,
        "provenance_anomalies": provenance_anomalies,
        "min_reconciled_target": min_reconciled_target,
        "progress_label": f"{provenance_verified_count}/{min_reconciled_target}",
        "hardened_readiness_gate_passed": hardened_gate_passed,
        "readiness_status": "READY_FOR_PROSPECTIVE_AUDIT" if hardened_gate_passed else "BLOCKED_AGUARDAR",
        "operational_decision": OPERATIONAL_DECISION,
    }


# ---------------------------------------------------------------------------
# Pillar 3: Enhanced Prospective Validation Ledger (JSONL + Anti-Lookahead)
# ---------------------------------------------------------------------------


def export_ledger_jsonl(ledger: ProspectiveValidationLedger) -> str:
    """Deterministically export a ProspectiveValidationLedger to canonical JSONL."""
    lines: list[str] = []
    for entry in ledger.entries:
        record = {
            "seq": entry.seq,
            "entry_type": entry.entry_type,
            "timestamp_ms": entry.timestamp_ms,
            "symbol": entry.symbol,
            "timeframe": entry.timeframe,
            "payload": entry.payload,
            "prev_hash": entry.prev_hash,
            "entry_hash": entry.entry_hash,
        }
        lines.append(json.dumps(record, sort_keys=True, separators=(",", ":")))
    return "\n".join(lines) + ("\n" if lines else "")


def load_and_verify_ledger_jsonl(
    jsonl_text: str,
    *,
    dev_cutoff_ms: int = DEV_CUTOFF_MS,
) -> dict[str, Any]:
    """Parse JSONL ledger, verify SHA-256 chain, sequence, monotonicity, and cutoff."""
    errors: list[str] = []
    entries: list[ProspectiveLedgerEntry] = []
    expected_prev = GENESIS_HASH
    last_ts = -1

    raw_lines = [ln for ln in jsonl_text.splitlines() if ln.strip()]
    for idx, line in enumerate(raw_lines):
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"LINE_{idx}_JSON_DECODE_ERROR:{exc.msg}")
            continue
        if not isinstance(obj, dict):
            errors.append(f"LINE_{idx}_NOT_OBJECT")
            continue

        seq = obj.get("seq")
        entry_type = obj.get("entry_type")
        ts = obj.get("timestamp_ms")
        symbol = obj.get("symbol")
        timeframe = obj.get("timeframe")
        payload = obj.get("payload")
        prev_hash = obj.get("prev_hash")
        entry_hash = obj.get("entry_hash")

        if seq != idx:
            errors.append(f"SEQ_MISMATCH_AT_{idx}")
        if not isinstance(ts, int) or ts <= dev_cutoff_ms:
            errors.append(f"TIMESTAMP_AT_OR_BEFORE_DEV_CUTOFF_AT_{idx}")
        elif last_ts >= 0 and ts < last_ts:
            errors.append(f"NON_MONOTONIC_TIMESTAMP_AT_{idx}")
        if isinstance(ts, int):
            last_ts = ts
        if timeframe not in SUPPORTED_TIMEFRAMES:
            errors.append(f"UNSUPPORTED_TIMEFRAME_AT_{idx}")
        if prev_hash != expected_prev:
            errors.append(f"PREV_HASH_MISMATCH_AT_{idx}")
        if not isinstance(payload, dict):
            errors.append(f"INVALID_PAYLOAD_AT_{idx}")
            continue

        expected_hash = _compute_ledger_entry_hash(
            seq=seq,
            entry_type=str(entry_type),
            timestamp_ms=int(ts) if isinstance(ts, int) else -1,
            symbol=str(symbol),
            timeframe=str(timeframe),
            payload=payload,
            prev_hash=str(prev_hash),
        )
        if entry_hash != expected_hash:
            errors.append(f"ENTRY_HASH_TAMPERED_AT_{idx}")

        entries.append(
            ProspectiveLedgerEntry(
                seq=int(seq) if isinstance(seq, int) else idx,
                entry_type=str(entry_type),
                timestamp_ms=int(ts) if isinstance(ts, int) else -1,
                symbol=str(symbol),
                timeframe=str(timeframe),
                payload=dict(payload),
                prev_hash=str(prev_hash),
                entry_hash=str(entry_hash),
            )
        )
        expected_prev = str(entry_hash)

    return {
        "valid": len(errors) == 0,
        "entry_count": len(entries),
        "dev_cutoff_ms": dev_cutoff_ms,
        "errors": errors,
        "entries": entries,
    }


def verify_strict_anti_lookahead(
    entries: Sequence[ProspectiveLedgerEntry],
    *,
    dev_cutoff_ms: int = DEV_CUTOFF_MS,
) -> dict[str, Any]:
    """Verify strict chronological anti-lookahead rules across predictions and outcomes."""
    violations: list[str] = []
    predictions: dict[str, ProspectiveLedgerEntry] = {}

    for entry in entries:
        if entry.timestamp_ms <= dev_cutoff_ms:
            violations.append(f"ENTRY_{entry.seq}_AT_OR_BEFORE_DEV_CUTOFF")
        if entry.entry_type == "PREDICTION":
            sid = str(entry.payload.get("signal_id", "")).strip()
            if not sid:
                violations.append(f"ENTRY_{entry.seq}_MISSING_SIGNAL_ID")
            else:
                predictions[sid] = entry
        elif entry.entry_type == "OFFICIAL_OUTCOME":
            sid = str(entry.payload.get("signal_id", "")).strip()
            pred = predictions.get(sid)
            if pred is None:
                violations.append(f"OUTCOME_WITHOUT_PRIOR_PREDICTION:{sid}")
                continue
            if entry.seq <= pred.seq:
                violations.append(f"OUTCOME_SEQ_BEFORE_PREDICTION:{sid}")
            if entry.timestamp_ms <= pred.timestamp_ms:
                violations.append(f"LOOKAHEAD_OUTCOME_BEFORE_PREDICTION_TS:{sid}")
            if entry.symbol != pred.symbol or entry.timeframe != pred.timeframe:
                violations.append(f"OUTCOME_SYMBOL_OR_TIMEFRAME_MISMATCH:{sid}")

    return {
        "anti_lookahead_passed": len(violations) == 0,
        "checked_entries": len(entries),
        "matched_predictions": len(predictions),
        "violations": violations,
    }


# ---------------------------------------------------------------------------
# Pillar 4: Objective Entry Criteria for Independent Prospective Validation
# ---------------------------------------------------------------------------


def evaluate_prospective_entry_criteria(
    *,
    xglobal_verified_docs: int = 0,
    reconciled_receipts_with_provenance: int = 0,
    neon_staging_validated: bool = False,
    microstructure_scope_qualified: bool = False,
) -> dict[str, Any]:
    """Evaluate all 6 objective gates required before starting prospective validation."""
    minimal_baseline = verify_minimal_frozen_baseline_profile()
    guardrails_ok = (
        REAL_ORDERS == 0
        and LIVE_EXECUTION == "DISABLED"
        and HOLDOUT == "FROZEN_AND_UNTOUCHED"
        and LIVE_COLLECTION_ENABLED is False
        and LIVE_BROKER_CONNECTION_ENABLED is False
        and SYNTHETIC_DATA == "PROHIBITED"
        and MARTINGALE == "1.0x_HARD_BLOCKED"
    )

    criteria = [
        {
            "id": "C1_XGLOBAL_8_OFFICIAL_DOCS",
            "passed": xglobal_verified_docs >= len(XGLOBAL_TECHNICAL_REQUIREMENTS),
            "current": f"{xglobal_verified_docs}/{len(XGLOBAL_TECHNICAL_REQUIREMENTS)}",
            "required": f"{len(XGLOBAL_TECHNICAL_REQUIREMENTS)}/{len(XGLOBAL_TECHNICAL_REQUIREMENTS)}",
            "owner": "EXTERNAL_XGLOBAL_AND_HUMAN",
        },
        {
            "id": "C2_RECONCILED_30_OFFICIAL_RECEIPTS_WITH_PROVENANCE",
            "passed": reconciled_receipts_with_provenance >= MIN_RECONCILED_RECEIPTS,
            "current": f"{reconciled_receipts_with_provenance}/{MIN_RECONCILED_RECEIPTS}",
            "required": f">={MIN_RECONCILED_RECEIPTS}/{MIN_RECONCILED_RECEIPTS}",
            "owner": "EXTERNAL_XGLOBAL_AND_HUMAN",
        },
        {
            "id": "C3_NEON_ISOLATED_STAGING_VALIDATED",
            "passed": bool(neon_staging_validated),
            "current": bool(neon_staging_validated),
            "required": True,
            "owner": "HUMAN_AUTHORIZATION",
        },
        {
            "id": "C4_MICROSTRUCTURE_FEED_QUALIFIED_OR_EXPLICIT_NON_OTC_SCOPE",
            "passed": bool(microstructure_scope_qualified),
            "current": bool(microstructure_scope_qualified),
            "required": True,
            "owner": "EXTERNAL_DATA_PROVIDER_AND_HUMAN",
        },
        {
            "id": "C5_MINIMAL_FROZEN_BASELINE_INTACT",
            "passed": bool(minimal_baseline.get("passed", False)),
            "current": bool(minimal_baseline.get("passed", False)),
            "required": True,
            "owner": "INTERNAL_VERIFIED",
        },
        {
            "id": "C6_HOLDOUT_FROZEN_AND_SAFETY_GUARDRAILS_LOCKED",
            "passed": guardrails_ok,
            "current": guardrails_ok,
            "required": True,
            "owner": "INTERNAL_VERIFIED",
        },
    ]

    passed_count = sum(1 for c in criteria if c["passed"])
    all_passed = passed_count == len(criteria)
    return {
        "can_start_prospective_validation": all_passed,
        "status": "READY_TO_START_PROSPECTIVE_VALIDATION" if all_passed else "BLOCKED_AGUARDAR",
        "passed_count": passed_count,
        "total_criteria": len(criteria),
        "progress_label": f"{passed_count}/{len(criteria)}",
        "breakeven_reference_wr_at_80": round(BREAKEVEN_WR_AT_80, 6),
        "payout_reference": DEFAULT_PAYOUT,
        "criteria": criteria,
        "operational_decision": OPERATIONAL_DECISION,
    }


def run_front_e_consolidation_audit() -> dict[str, Any]:
    """Execute full offline Front E readiness consolidation audit."""
    consolidated = run_consolidated_fronts_b_c_d_audit()
    reconciliation_hardened = reconcile_with_verifiable_provenance(
        signals=[],
        receipts=[],
        provenances={},
    )
    neon_offline = run_offline_neon_staging_harness()
    entry_criteria = evaluate_prospective_entry_criteria(
        xglobal_verified_docs=0,
        reconciled_receipts_with_provenance=0,
        neon_staging_validated=bool(neon_offline.get("staging_validated", False)),
        microstructure_scope_qualified=False,
    )
    return {
        "front": "FRONT_E_READINESS_CONSOLIDATION",
        "mode": FRONT_E_MODE,
        "generated_at_ms": int(time.time() * 1000),
        "guardrails": guardrails_snapshot(),
        "consolidated_audit": consolidated,
        "reconciliation_hardened_baseline": reconciliation_hardened,
        "neon_staging_offline_status": {
            "all_offline_checks_passed": neon_offline["all_offline_checks_passed"],
            "properties_passed": neon_offline["properties_passed"],
            "properties_total": neon_offline["properties_total"],
            "staging_validated": neon_offline["staging_validated"],
            "live_neon_connected": neon_offline["live_neon_connected"],
            "psycopg_installed_by_harness": neon_offline["psycopg_installed_by_harness"],
        },
        "prospective_entry_criteria": entry_criteria,
        "operational_decision": OPERATIONAL_DECISION,
    }
