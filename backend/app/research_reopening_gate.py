"""Ciclos 93-95: Gate Declarativo de Reabertura de Pesquisa Direcional (Fail-Closed).

Impede a reabertura de qualquer ciclo de pesquisa direcional enquanto nao houver
evidencia verificavel de documentacao oficial da corretora (ou fonte alternativa
auditada), comprovantes conciliados acima do limite minimo, ausencia de conflito
de liquidacao acima do limite, integridade SHA-256 e holdout congelado intacto.

Travas inegociaveis:
- REAL_ORDERS = 0
- LIVE_EXECUTION = "DISABLED"
- LIVE_COLLECTION_ENABLED = False
- LIVE_BROKER_CONNECTION_ENABLED = False
- SYNTHETIC_DATA = "PROHIBITED"
- MARTINGALE = "1.0x_HARD_BLOCKED"
- HOLDOUT = "FROZEN_AND_UNTOUCHED"
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Mapping

from .settlement_verification import XGLOBAL_DOCUMENTATION_STATUS

REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
HOLDOUT_STATUS: str = "FROZEN_AND_UNTOUCHED"

STATUS_BLOCKED_AGUARDAR: str = "BLOCKED_AGUARDAR"
STATUS_ELIGIBLE_OFFLINE_ONLY: str = "ELIGIBLE_FOR_OFFLINE_RESEARCH_ONLY"

# Minimo absoluto de comprovantes conciliados (alem da taxa), para impedir que
# amostras minusculas (ex.: 1/1 = 100%) reabram a pesquisa direcional.
DEFAULT_MIN_RECONCILED_COUNT: int = 30
REASON_RECONCILED_COUNT_BELOW_MINIMUM: str = "RECONCILED_RECEIPT_COUNT_BELOW_MINIMUM"


def _canonical_sha256(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _guardrails_snapshot() -> dict[str, Any]:
    return {
        "REAL_ORDERS": REAL_ORDERS,
        "LIVE_EXECUTION": LIVE_EXECUTION,
        "HOLDOUT": HOLDOUT_STATUS,
        "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
        "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
        "SYNTHETIC_DATA": SYNTHETIC_DATA,
        "MARTINGALE": MARTINGALE,
    }


@dataclass(frozen=True)
class ReopeningGateInput:
    """Entrada declarativa para avaliacao de reabertura de pesquisa direcional."""

    source_name: str
    official_broker_docs_verified: bool = False
    alternative_source_audited: bool = False
    audited_alternative_source_ref: str | None = None
    reconciled_receipt_count: int = 0
    total_evaluated_records: int = 0
    conflict_receipt_count: int = 0
    provenance_sha256_valid: bool = False
    holdout_frozen_intact: bool = False
    synthetic_data_present: bool = False
    min_reconciled_rate: float = 0.0
    max_conflict_rate: float = 0.0
    min_reconciled_count: int = DEFAULT_MIN_RECONCILED_COUNT


def _is_valid_nonneg_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _is_valid_positive_int(val: Any) -> bool:
    """Inteiro estrito (bool rejeitado) maior ou igual a 1."""
    return isinstance(val, int) and not isinstance(val, bool) and val >= 1


def _is_valid_unit_float(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    f = float(val)
    return math.isfinite(f) and 0.0 <= f <= 1.0


def evaluate_reopening_gate(gate_input: ReopeningGateInput) -> dict[str, Any]:
    """Avalia de forma deterministica e fail-closed se pesquisa direcional pode ser reaberta.

    Qualquer condicao ausente, invalida ou abaixo do limite retorna BLOCKED_AGUARDAR.
    Mesmo no cenario teorico de aprovacao offline, nunca autoriza execucao real.
    """
    blocking_reasons: list[str] = []

    source_ok = isinstance(gate_input.source_name, str) and bool(gate_input.source_name.strip())
    counts_ok = (
        _is_valid_nonneg_int(gate_input.reconciled_receipt_count)
        and _is_valid_nonneg_int(gate_input.total_evaluated_records)
        and _is_valid_nonneg_int(gate_input.conflict_receipt_count)
    )
    thresholds_ok = (
        _is_valid_unit_float(gate_input.min_reconciled_rate)
        and _is_valid_unit_float(gate_input.max_conflict_rate)
    )
    min_count_valid = _is_valid_positive_int(gate_input.min_reconciled_count)
    bounds_ok = (
        counts_ok
        and gate_input.reconciled_receipt_count <= gate_input.total_evaluated_records
        and gate_input.conflict_receipt_count <= gate_input.total_evaluated_records
    )

    inputs_valid = source_ok and counts_ok and thresholds_ok and bounds_ok and min_count_valid
    if not inputs_valid:
        blocking_reasons.append("INVALID_GATE_INPUT")

    # (a) Documentacao oficial verificavel da corretora OU fonte alternativa formalmente auditada
    has_audited_alt = (
        bool(gate_input.alternative_source_audited)
        and isinstance(gate_input.audited_alternative_source_ref, str)
        and bool(gate_input.audited_alternative_source_ref.strip())
    )
    docs_or_audited_source_ok = bool(gate_input.official_broker_docs_verified) or has_audited_alt
    if not docs_or_audited_source_ok:
        blocking_reasons.append("OFFICIAL_DOCUMENTATION_OR_AUDITED_SOURCE_MISSING")

    # (b) Taxa minima de comprovantes conciliados > 0% (ou >= min_reconciled_rate se configurado > 0)
    if inputs_valid and gate_input.total_evaluated_records > 0:
        reconciled_rate = gate_input.reconciled_receipt_count / gate_input.total_evaluated_records
        conflict_rate = gate_input.conflict_receipt_count / gate_input.total_evaluated_records
        min_req = float(gate_input.min_reconciled_rate)
        max_conf = float(gate_input.max_conflict_rate)
        if min_req == 0.0:
            reconciled_rate_ok = reconciled_rate > 0.0
        else:
            reconciled_rate_ok = reconciled_rate >= min_req
        conflict_rate_ok = conflict_rate <= max_conf
    else:
        reconciled_rate = 0.0
        conflict_rate = 1.0
        reconciled_rate_ok = False
        conflict_rate_ok = False

    if not reconciled_rate_ok:
        blocking_reasons.append("RECONCILED_RECEIPT_RATE_BELOW_THRESHOLD")

    # (b2) Contagem minima absoluta de comprovantes conciliados (default 30),
    # independente da taxa: 1/1 = 100% continua bloqueado.
    reconciled_count_ok = (
        min_count_valid
        and _is_valid_nonneg_int(gate_input.reconciled_receipt_count)
        and gate_input.reconciled_receipt_count >= gate_input.min_reconciled_count
    )
    if not reconciled_count_ok:
        blocking_reasons.append(REASON_RECONCILED_COUNT_BELOW_MINIMUM)

    # (c) Ausencia de conflito de liquidacao acima do limite
    if not conflict_rate_ok:
        blocking_reasons.append("SETTLEMENT_CONFLICT_RATE_EXCEEDED")

    # (d) Proveniencia SHA-256 integra, holdout congelado intacto e zero dados sinteticos
    provenance_ok = bool(gate_input.provenance_sha256_valid)
    if not provenance_ok:
        blocking_reasons.append("PROVENANCE_SHA256_INVALID")

    holdout_ok = bool(gate_input.holdout_frozen_intact)
    if not holdout_ok:
        blocking_reasons.append("HOLDOUT_INTEGRITY_COMPROMISED")

    no_synthetic_ok = not bool(gate_input.synthetic_data_present)
    if not no_synthetic_ok:
        blocking_reasons.append("SYNTHETIC_DATA_PROHIBITED")

    checks = {
        "inputs_valid": inputs_valid,
        "documentation_or_audited_source": docs_or_audited_source_ok,
        "reconciled_receipt_rate": reconciled_rate_ok,
        "reconciled_receipt_count": reconciled_count_ok,
        "settlement_conflict_rate": conflict_rate_ok,
        "provenance_sha256_integrity": provenance_ok,
        "holdout_frozen_integrity": holdout_ok,
        "no_synthetic_data": no_synthetic_ok,
    }

    can_reopen = len(blocking_reasons) == 0
    status = STATUS_ELIGIBLE_OFFLINE_ONLY if can_reopen else STATUS_BLOCKED_AGUARDAR
    decision = STATUS_ELIGIBLE_OFFLINE_ONLY if can_reopen else "AGUARDAR"

    core_payload = {
        "source_name": gate_input.source_name if isinstance(gate_input.source_name, str) else "",
        "status": status,
        "decision": decision,
        "can_reopen_directional_research": can_reopen,
        "live_execution_authorized": False,
        "real_orders": REAL_ORDERS,
        "checks": checks,
        "blocking_reasons": blocking_reasons,
        "metrics": {
            "total_evaluated_records": gate_input.total_evaluated_records if counts_ok else None,
            "reconciled_receipt_count": gate_input.reconciled_receipt_count if counts_ok else None,
            "conflict_receipt_count": gate_input.conflict_receipt_count if counts_ok else None,
            "reconciled_rate": round(reconciled_rate, 6),
            "conflict_rate": round(conflict_rate, 6),
            "min_reconciled_rate": round(float(gate_input.min_reconciled_rate), 6) if thresholds_ok else None,
            "min_reconciled_count": gate_input.min_reconciled_count if min_count_valid else None,
            "max_conflict_rate": round(float(gate_input.max_conflict_rate), 6) if thresholds_ok else None,
        },
        "guardrails": _guardrails_snapshot(),
    }
    return {
        **core_payload,
        "audit_sha256": _canonical_sha256(core_payload),
    }


def evaluate_from_reconciliation_report(
    reconciliation_report: Mapping[str, Any],
    *,
    source_name: str = "XGLOBAL_OTC_PUBLIC_FEED",
    official_broker_docs_verified: bool | None = None,
    alternative_source_audited: bool = False,
    audited_alternative_source_ref: str | None = None,
    provenance_sha256_valid: bool = True,
    holdout_frozen_intact: bool = True,
    synthetic_data_present: bool = False,
    min_reconciled_rate: float = 0.0,
    max_conflict_rate: float = 0.0,
    min_reconciled_count: int = DEFAULT_MIN_RECONCILED_COUNT,
) -> dict[str, Any]:
    """Avalia o gate diretamente a partir do relatorio gerado por SettlementReconciler."""
    docs_ok = (
        bool(XGLOBAL_DOCUMENTATION_STATUS["private_trade_api_documented"])
        if official_broker_docs_verified is None
        else bool(official_broker_docs_verified)
    )
    total_records = int(reconciliation_report.get("total_records", 0))
    reconciled = int(reconciliation_report.get("reconciled_count", reconciliation_report.get("reconciled", 0)))
    conflicting = int(reconciliation_report.get("conflicting_count", reconciliation_report.get("conflicting", 0)))

    gate_in = ReopeningGateInput(
        source_name=source_name,
        official_broker_docs_verified=docs_ok,
        alternative_source_audited=alternative_source_audited,
        audited_alternative_source_ref=audited_alternative_source_ref,
        reconciled_receipt_count=reconciled,
        total_evaluated_records=total_records,
        conflict_receipt_count=conflicting,
        provenance_sha256_valid=provenance_sha256_valid,
        holdout_frozen_intact=holdout_frozen_intact,
        synthetic_data_present=synthetic_data_present,
        min_reconciled_rate=min_reconciled_rate,
        max_conflict_rate=max_conflict_rate,
        min_reconciled_count=min_reconciled_count,
    )
    return evaluate_reopening_gate(gate_in)
