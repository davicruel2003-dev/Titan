"""Ciclos 111-113: Especificacao e Validador Offline do Pacote de Evidencia da Corretora.

Padroniza o pacote de evidencia exigido para que o research_reopening_gate possa,
no futuro, deixar de retornar BLOCKED_AGUARDAR, e fornece o analisador deterministico
de sensibilidade (Ciclos 114-116) do win rate de breakeven em funcao de payout efetivo,
custo/spread/taxa e divergencia de liquidacao.

Pre-requisitos verificados (todos obrigatorios, fail-closed):
  (a) Documentacao oficial verificavel da corretora (URL HTTPS) cobrindo regras de
      historico E de liquidacao, com SHA-256 do conteudo ou metadados de captura verificados.
  (b) Lote de recibos importado via BrokerReceiptImporter e conciliado via
      SettlementReconciler com >= 30 conciliacoes validas, taxa conciliada acima do
      limite e zero conflito critico (1/1 = 100% continua bloqueado).
  (c) Janela de payout/custo efetivo documentada (payout_min, payout_max,
      effective_fee_or_slippage, janela observada, n_observations >= 30, source_reference);
      payout 80% assumido com custo zero e proibido.
  (d) Proveniencia SHA-256 integra, holdout congelado intacto e synthetic_data_present=False.

Travas inegociaveis:
- REAL_ORDERS = 0
- LIVE_EXECUTION = "DISABLED"
- LIVE_COLLECTION_ENABLED = False
- LIVE_BROKER_CONNECTION_ENABLED = False
- SYNTHETIC_DATA = "PROHIBITED"
- MARTINGALE = "1.0x_HARD_BLOCKED"
- HOLDOUT = "FROZEN_AND_UNTOUCHED"

Este modulo e estritamente offline/diagnostico: nao faz requisicoes de rede, nao
conecta a corretora, nao gera dados e nunca autoriza execucao. Mesmo um manifesto
completo apenas torna a pesquisa elegivel para revisao OFFLINE.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
import re
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from .architecture_registry import (
    EXPERIMENTAL_PROFILE_LEGACY_FULL,
    EXPERIMENTAL_PROFILE_MINIMAL_FROZEN,
    PIPELINE_MODULE_CLASSIFICATION,
    resolve_offline_experimental_modules,
)
from .research_reopening_gate import (
    DEFAULT_MIN_RECONCILED_COUNT,
    STATUS_BLOCKED_AGUARDAR,
    STATUS_ELIGIBLE_OFFLINE_ONLY,
    ReopeningGateInput,
    evaluate_from_reconciliation_report,
    evaluate_reopening_gate,
)
from .settlement_verification import (
    XGLOBAL_DOCUMENTATION_STATUS,
    BrokerReceiptImporter,
    SettlementReconciler,
)

REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
HOLDOUT_STATUS: str = "FROZEN_AND_UNTOUCHED"
EVIDENCE_MODE: str = "OFFLINE_DIAGNOSTIC_ONLY"

MIN_RECONCILED_RECEIPTS: int = DEFAULT_MIN_RECONCILED_COUNT  # 30
MIN_PAYOUT_OBSERVATIONS: int = 30
ASSUMED_DEFAULT_PAYOUT: float = 0.80

# Referencias reservadas/placeholder nunca sao documentacao oficial verificavel.
_PLACEHOLDER_HOSTS: frozenset[str] = frozenset(
    {"localhost", "example.com", "example.org", "example.net", "127.0.0.1", "0.0.0.0"}
)
_PLACEHOLDER_TLDS: tuple[str, ...] = (".invalid", ".test", ".example", ".localhost", ".local")
_PLACEHOLDER_TOKENS: tuple[str, ...] = (
    "placeholder",
    "todo",
    "tbd",
    "changeme",
    "your-",
    "your_",
    "<",
    ">",
    "xxx",
    "lorem",
    "dummy",
    "mock",
    "fake",
    "synthetic",
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Motivos estruturados de bloqueio.
REASON_DOC_MISSING = "OFFICIAL_DOCUMENTATION_MISSING"
REASON_DOC_NOT_HTTPS = "OFFICIAL_DOCUMENTATION_URL_NOT_HTTPS"
REASON_DOC_PLACEHOLDER = "OFFICIAL_DOCUMENTATION_PLACEHOLDER_OR_UNVERIFIABLE_REFERENCE"
REASON_DOC_UNVERIFIED = "OFFICIAL_DOCUMENTATION_NOT_VERIFIED"
REASON_DOC_SCOPE = "OFFICIAL_DOCUMENTATION_SCOPE_INCOMPLETE_HISTORY_OR_SETTLEMENT"
REASON_DOC_INTEGRITY = "OFFICIAL_DOCUMENTATION_SHA256_OR_CAPTURE_METADATA_MISSING"
REASON_DOC_SYNTHETIC = "OFFICIAL_DOCUMENTATION_SYNTHETIC_OR_MOCK_FLAG"
REASON_RECEIPTS_MISSING = "RECEIPT_BATCH_MISSING"
REASON_RECEIPTS_NOT_IMPORTED = "RECEIPT_BATCH_NOT_IMPORTED_VIA_BROKER_RECEIPT_IMPORTER"
REASON_RECEIPTS_NOT_RECONCILED = "RECEIPT_BATCH_NOT_RECONCILED_VIA_SETTLEMENT_RECONCILER"
REASON_RECEIPTS_COUNT = "RECONCILED_RECEIPT_COUNT_BELOW_MINIMUM"
REASON_RECEIPTS_RATE = "RECONCILED_RECEIPT_RATE_BELOW_THRESHOLD"
REASON_RECEIPTS_CONFLICT = "CRITICAL_SETTLEMENT_CONFLICT_PRESENT"
REASON_RECEIPTS_SYNTHETIC = "RECEIPT_BATCH_SYNTHETIC_OR_MOCK_FLAG"
REASON_RECEIPTS_INVALID = "RECEIPT_BATCH_INVALID_COUNTS"
REASON_PAYOUT_MISSING = "EFFECTIVE_PAYOUT_WINDOW_MISSING"
REASON_PAYOUT_INCOMPLETE = "EFFECTIVE_PAYOUT_WINDOW_INCOMPLETE"
REASON_PAYOUT_UNVERIFIED = "EFFECTIVE_PAYOUT_WINDOW_UNVERIFIED"
REASON_PAYOUT_ASSUMED = "ASSUMED_PAYOUT_80_ZERO_COST_FORBIDDEN"
REASON_PAYOUT_N = "PAYOUT_OBSERVATIONS_BELOW_MINIMUM"
REASON_PAYOUT_SOURCE = "PAYOUT_SOURCE_REFERENCE_MISSING_OR_UNVERIFIABLE"
REASON_PAYOUT_WINDOW = "PAYOUT_OBSERVATION_WINDOW_INVALID"
REASON_PAYOUT_RANGE = "PAYOUT_RANGE_INVALID"
REASON_PROVENANCE = "PROVENANCE_SHA256_INVALID"
REASON_HOLDOUT = "HOLDOUT_INTEGRITY_COMPROMISED"
REASON_SYNTHETIC = "SYNTHETIC_DATA_PROHIBITED"
REASON_MANIFEST_INVALID = "INVALID_MANIFEST_INPUT"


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


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def is_valid_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.match(value.strip().lower()))


def classify_reference(reference: Any) -> dict[str, Any]:
    """Classifica uma referencia documental sem acessar a rede.

    Retorna flags: present, https, placeholder, host.
    """
    if not isinstance(reference, str) or not reference.strip():
        return {"present": False, "https": False, "placeholder": False, "host": None}
    ref = reference.strip()
    lowered = ref.lower()
    try:
        parsed = urlparse(ref)
    except ValueError:
        return {"present": True, "https": False, "placeholder": True, "host": None}
    host = (parsed.hostname or "").lower()
    placeholder = (
        any(tok in lowered for tok in _PLACEHOLDER_TOKENS)
        or host in _PLACEHOLDER_HOSTS
        or any(host.endswith(tld) for tld in _PLACEHOLDER_TLDS)
        or not host
        or "." not in host
    )
    https = parsed.scheme.lower() == "https" and bool(host)
    return {"present": True, "https": https, "placeholder": placeholder, "host": host or None}


# =====================================================================
# SCHEMA DECLARATIVO
# =====================================================================


@dataclass(frozen=True)
class OfficialDocumentationEvidence:
    """(a) Documento/URL oficial verificavel cobrindo historico e liquidacao."""

    reference_url: str | None = None
    verified: bool = False
    covers_historical_feed_rules: bool = False
    covers_settlement_rules: bool = False
    content_sha256: str | None = None
    capture_metadata: Mapping[str, Any] | None = None
    synthetic_or_mock: bool = False


@dataclass(frozen=True)
class ReconciledReceiptBatchEvidence:
    """(b) Lote de recibos importado e conciliado."""

    imported_via_broker_receipt_importer: bool = False
    reconciled_via_settlement_reconciler: bool = False
    importer_accepted_count: int = 0
    reconciled_count: int = 0
    total_evaluated_records: int = 0
    critical_conflict_count: int = 0
    min_reconciled_count: int = MIN_RECONCILED_RECEIPTS
    min_reconciled_rate: float = 0.0
    synthetic_or_mock: bool = False


@dataclass(frozen=True)
class EffectivePayoutWindow:
    """(c) Janela de payout/custo efetivo documentada."""

    payout_min: float | None = None
    payout_max: float | None = None
    effective_fee_or_slippage: float | None = None
    observed_window_start_ms: int | None = None
    observed_window_end_ms: int | None = None
    n_observations: int = 0
    source_reference: str | None = None
    payout_verified: bool = False
    assumed_default_payout: bool = False


@dataclass(frozen=True)
class BrokerEvidenceManifest:
    """Pacote declarativo completo de evidencia da corretora."""

    source_name: str
    official_documentation: OfficialDocumentationEvidence | None = None
    receipt_batch: ReconciledReceiptBatchEvidence | None = None
    payout_window: EffectivePayoutWindow | None = None
    provenance_sha256_valid: bool = False
    holdout_frozen_intact: bool = False
    synthetic_data_present: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# =====================================================================
# VALIDACAO POR PRE-REQUISITO
# =====================================================================


def _validate_documentation(doc: Any) -> tuple[bool, list[str], dict[str, Any]]:
    reasons: list[str] = []
    if doc is None:
        return False, [REASON_DOC_MISSING], {"present": False}
    if isinstance(doc, Mapping):
        doc = OfficialDocumentationEvidence(**{k: v for k, v in doc.items() if k in OfficialDocumentationEvidence.__dataclass_fields__})
    if not isinstance(doc, OfficialDocumentationEvidence):
        return False, [REASON_DOC_MISSING, REASON_MANIFEST_INVALID], {"present": False}

    ref = classify_reference(doc.reference_url)
    if not ref["present"]:
        reasons.append(REASON_DOC_MISSING)
    else:
        if not ref["https"]:
            reasons.append(REASON_DOC_NOT_HTTPS)
        if ref["placeholder"]:
            reasons.append(REASON_DOC_PLACEHOLDER)
    if doc.verified is not True:
        reasons.append(REASON_DOC_UNVERIFIED)
    if doc.covers_historical_feed_rules is not True or doc.covers_settlement_rules is not True:
        reasons.append(REASON_DOC_SCOPE)
    sha_ok = is_valid_sha256(doc.content_sha256)
    cap = doc.capture_metadata
    cap_ok = (
        isinstance(cap, Mapping)
        and cap.get("verified") is True
        and is_valid_sha256(cap.get("capture_sha256"))
        and isinstance(cap.get("captured_at_utc"), str)
        and bool(str(cap.get("captured_at_utc")).strip())
    )
    if not (sha_ok or cap_ok):
        reasons.append(REASON_DOC_INTEGRITY)
    if bool(doc.synthetic_or_mock):
        reasons.append(REASON_DOC_SYNTHETIC)
    details = {
        "present": ref["present"],
        "https": ref["https"],
        "placeholder": ref["placeholder"],
        "host": ref["host"],
        "verified": doc.verified is True,
        "covers_historical_feed_rules": doc.covers_historical_feed_rules is True,
        "covers_settlement_rules": doc.covers_settlement_rules is True,
        "content_sha256_valid": sha_ok,
        "capture_metadata_verified": cap_ok,
    }
    return len(reasons) == 0, reasons, details


def _validate_receipt_batch(batch: Any) -> tuple[bool, list[str], dict[str, Any]]:
    if batch is None:
        return False, [REASON_RECEIPTS_MISSING], {"present": False}
    if isinstance(batch, Mapping):
        batch = ReconciledReceiptBatchEvidence(**{k: v for k, v in batch.items() if k in ReconciledReceiptBatchEvidence.__dataclass_fields__})
    if not isinstance(batch, ReconciledReceiptBatchEvidence):
        return False, [REASON_RECEIPTS_MISSING, REASON_MANIFEST_INVALID], {"present": False}

    reasons: list[str] = []
    if batch.imported_via_broker_receipt_importer is not True:
        reasons.append(REASON_RECEIPTS_NOT_IMPORTED)
    if batch.reconciled_via_settlement_reconciler is not True:
        reasons.append(REASON_RECEIPTS_NOT_RECONCILED)

    counts_valid = (
        _is_strict_int(batch.reconciled_count)
        and _is_strict_int(batch.total_evaluated_records)
        and _is_strict_int(batch.critical_conflict_count)
        and _is_strict_int(batch.importer_accepted_count)
        and batch.reconciled_count >= 0
        and batch.total_evaluated_records >= 0
        and batch.critical_conflict_count >= 0
        and batch.importer_accepted_count >= 0
        and batch.reconciled_count <= batch.total_evaluated_records
        and batch.critical_conflict_count <= batch.total_evaluated_records
    )
    # O minimo absoluto nunca pode ser afrouxado abaixo de 30.
    min_count_valid = _is_strict_int(batch.min_reconciled_count) and batch.min_reconciled_count >= MIN_RECONCILED_RECEIPTS
    rate_valid = _is_finite_number(batch.min_reconciled_rate) and 0.0 <= float(batch.min_reconciled_rate) <= 1.0
    if not (counts_valid and min_count_valid and rate_valid):
        reasons.append(REASON_RECEIPTS_INVALID)

    reconciled_rate = (
        batch.reconciled_count / batch.total_evaluated_records
        if counts_valid and batch.total_evaluated_records > 0
        else 0.0
    )
    count_ok = counts_valid and min_count_valid and batch.reconciled_count >= batch.min_reconciled_count
    if not count_ok:
        reasons.append(REASON_RECEIPTS_COUNT)
    if counts_valid and rate_valid and batch.total_evaluated_records > 0:
        min_req = float(batch.min_reconciled_rate)
        rate_ok = reconciled_rate > 0.0 if min_req == 0.0 else reconciled_rate >= min_req
    else:
        rate_ok = False
    if not rate_ok:
        reasons.append(REASON_RECEIPTS_RATE)
    conflict_ok = counts_valid and batch.critical_conflict_count == 0
    if not conflict_ok:
        reasons.append(REASON_RECEIPTS_CONFLICT)
    if bool(batch.synthetic_or_mock):
        reasons.append(REASON_RECEIPTS_SYNTHETIC)

    details = {
        "present": True,
        "imported_via_broker_receipt_importer": batch.imported_via_broker_receipt_importer is True,
        "reconciled_via_settlement_reconciler": batch.reconciled_via_settlement_reconciler is True,
        "importer_accepted_count": batch.importer_accepted_count if _is_strict_int(batch.importer_accepted_count) else None,
        "reconciled_count": batch.reconciled_count if counts_valid else None,
        "total_evaluated_records": batch.total_evaluated_records if counts_valid else None,
        "critical_conflict_count": batch.critical_conflict_count if counts_valid else None,
        "reconciled_rate": round(reconciled_rate, 6),
        "min_reconciled_count": batch.min_reconciled_count if min_count_valid else None,
        "min_reconciled_rate": float(batch.min_reconciled_rate) if rate_valid else None,
    }
    return len(reasons) == 0, reasons, details


def _validate_payout_window(win: Any) -> tuple[bool, list[str], dict[str, Any]]:
    if win is None:
        return False, [REASON_PAYOUT_MISSING], {"present": False}
    if isinstance(win, Mapping):
        win = EffectivePayoutWindow(**{k: v for k, v in win.items() if k in EffectivePayoutWindow.__dataclass_fields__})
    if not isinstance(win, EffectivePayoutWindow):
        return False, [REASON_PAYOUT_MISSING, REASON_MANIFEST_INVALID], {"present": False}

    reasons: list[str] = []
    required = {
        "payout_min": win.payout_min,
        "payout_max": win.payout_max,
        "effective_fee_or_slippage": win.effective_fee_or_slippage,
        "observed_window_start_ms": win.observed_window_start_ms,
        "observed_window_end_ms": win.observed_window_end_ms,
    }
    missing = [k for k, v in required.items() if v is None]
    if missing:
        reasons.append(REASON_PAYOUT_INCOMPLETE)

    range_ok = (
        _is_finite_number(win.payout_min)
        and _is_finite_number(win.payout_max)
        and 0.0 < float(win.payout_min) <= float(win.payout_max) <= 2.0
        and _is_finite_number(win.effective_fee_or_slippage)
        and 0.0 <= float(win.effective_fee_or_slippage) < 1.0
    )
    if not missing and not range_ok:
        reasons.append(REASON_PAYOUT_RANGE)

    window_ok = (
        _is_strict_int(win.observed_window_start_ms)
        and _is_strict_int(win.observed_window_end_ms)
        and win.observed_window_start_ms >= 0
        and win.observed_window_end_ms > win.observed_window_start_ms
    )
    if not missing and not window_ok:
        reasons.append(REASON_PAYOUT_WINDOW)

    n_ok = _is_strict_int(win.n_observations) and win.n_observations >= MIN_PAYOUT_OBSERVATIONS
    if not n_ok:
        reasons.append(REASON_PAYOUT_N)

    src = classify_reference(win.source_reference)
    src_text_ok = isinstance(win.source_reference, str) and bool(win.source_reference.strip())
    # source_reference pode ser URL HTTPS oficial ou identificador de lote de recibos
    # com SHA-256; nunca placeholder.
    src_ok = src_text_ok and not any(tok in str(win.source_reference).lower() for tok in _PLACEHOLDER_TOKENS)
    if src_text_ok and "://" in str(win.source_reference) and (not src["https"] or src["placeholder"]):
        src_ok = False
    if not src_ok:
        reasons.append(REASON_PAYOUT_SOURCE)

    if win.payout_verified is not True:
        reasons.append(REASON_PAYOUT_UNVERIFIED)

    assumed_80_zero_cost = (
        bool(win.assumed_default_payout)
        or (
            win.payout_verified is not True
            and _is_finite_number(win.payout_min)
            and _is_finite_number(win.payout_max)
            and math.isclose(float(win.payout_min), ASSUMED_DEFAULT_PAYOUT, abs_tol=1e-12)
            and math.isclose(float(win.payout_max), ASSUMED_DEFAULT_PAYOUT, abs_tol=1e-12)
            and (win.effective_fee_or_slippage is None or (
                _is_finite_number(win.effective_fee_or_slippage) and math.isclose(float(win.effective_fee_or_slippage), 0.0, abs_tol=1e-12)
            ))
        )
    )
    if assumed_80_zero_cost:
        reasons.append(REASON_PAYOUT_ASSUMED)

    details = {
        "present": True,
        "missing_fields": missing,
        "payout_min": float(win.payout_min) if _is_finite_number(win.payout_min) else None,
        "payout_max": float(win.payout_max) if _is_finite_number(win.payout_max) else None,
        "effective_fee_or_slippage": float(win.effective_fee_or_slippage) if _is_finite_number(win.effective_fee_or_slippage) else None,
        "n_observations": win.n_observations if _is_strict_int(win.n_observations) else None,
        "payout_verified": win.payout_verified is True,
        "assumed_default_payout": bool(win.assumed_default_payout),
        "source_reference_ok": src_ok,
    }
    return len(reasons) == 0, reasons, details


def validate_broker_evidence_manifest(manifest: BrokerEvidenceManifest | Mapping[str, Any]) -> dict[str, Any]:
    """Valida offline e fail-closed o pacote de evidencia da corretora.

    Retorna status BLOCKED_AGUARDAR com todos os motivos estruturados quando qualquer
    pre-requisito falha; caso contrario ELIGIBLE_FOR_OFFLINE_RESEARCH_ONLY.
    Nunca autoriza execucao real (real_orders=0, live_execution_authorized=False).
    """
    reasons: list[str] = []
    if isinstance(manifest, Mapping):
        try:
            manifest = _manifest_from_mapping(manifest)
        except (TypeError, ValueError):
            manifest = None  # type: ignore[assignment]
    if not isinstance(manifest, BrokerEvidenceManifest):
        core = _result_payload("", [REASON_MANIFEST_INVALID], {}, {}, {}, {})
        return {**core, "audit_sha256": _canonical_sha256(core)}

    source_ok = isinstance(manifest.source_name, str) and bool(manifest.source_name.strip())
    if not source_ok:
        reasons.append(REASON_MANIFEST_INVALID)

    doc_ok, doc_reasons, doc_details = _validate_documentation(manifest.official_documentation)
    rec_ok, rec_reasons, rec_details = _validate_receipt_batch(manifest.receipt_batch)
    pay_ok, pay_reasons, pay_details = _validate_payout_window(manifest.payout_window)
    reasons.extend(doc_reasons)
    reasons.extend(rec_reasons)
    reasons.extend(pay_reasons)

    prov_ok = manifest.provenance_sha256_valid is True
    if not prov_ok:
        reasons.append(REASON_PROVENANCE)
    hold_ok = manifest.holdout_frozen_intact is True
    if not hold_ok:
        reasons.append(REASON_HOLDOUT)
    no_synth = manifest.synthetic_data_present is False
    if not no_synth:
        reasons.append(REASON_SYNTHETIC)

    # dedupe preservando ordem
    seen: set[str] = set()
    ordered = [r for r in reasons if not (r in seen or seen.add(r))]

    checks = {
        "source_name_valid": source_ok,
        "official_documentation": doc_ok,
        "reconciled_receipt_batch": rec_ok,
        "effective_payout_window": pay_ok,
        "provenance_sha256_integrity": prov_ok,
        "holdout_frozen_integrity": hold_ok,
        "no_synthetic_data": no_synth,
    }
    core = _result_payload(
        manifest.source_name if source_ok else "",
        ordered,
        checks,
        doc_details,
        rec_details,
        pay_details,
    )
    return {**core, "audit_sha256": _canonical_sha256(core)}


def _result_payload(
    source_name: str,
    reasons: list[str],
    checks: Mapping[str, Any],
    doc_details: Mapping[str, Any],
    rec_details: Mapping[str, Any],
    pay_details: Mapping[str, Any],
) -> dict[str, Any]:
    passed = len(reasons) == 0
    missing_prerequisites = []
    if not checks.get("official_documentation", False):
        missing_prerequisites.append("a_official_documentation")
    if not checks.get("reconciled_receipt_batch", False):
        missing_prerequisites.append("b_reconciled_receipt_batch")
    if not checks.get("effective_payout_window", False):
        missing_prerequisites.append("c_effective_payout_window")
    if not (
        checks.get("provenance_sha256_integrity", False)
        and checks.get("holdout_frozen_integrity", False)
        and checks.get("no_synthetic_data", False)
    ):
        missing_prerequisites.append("d_provenance_holdout_no_synthetic")
    return {
        "source_name": source_name,
        "mode": EVIDENCE_MODE,
        "status": STATUS_ELIGIBLE_OFFLINE_ONLY if passed else STATUS_BLOCKED_AGUARDAR,
        "decision": STATUS_ELIGIBLE_OFFLINE_ONLY if passed else "AGUARDAR",
        "evidence_complete": passed,
        "can_reopen_directional_research": False if not passed else True,
        "offline_review_only": True,
        "live_execution_authorized": False,
        "live_execution_enabled": False,
        "real_orders": REAL_ORDERS,
        "checks": dict(checks),
        "missing_prerequisites": missing_prerequisites,
        "blocking_reasons": list(reasons),
        "details": {
            "official_documentation": dict(doc_details),
            "receipt_batch": dict(rec_details),
            "payout_window": dict(pay_details),
        },
        "guardrails": _guardrails_snapshot(),
    }


def _manifest_from_mapping(data: Mapping[str, Any]) -> BrokerEvidenceManifest:
    def _sub(cls: Any, val: Any) -> Any:
        if val is None or isinstance(val, cls):
            return val
        if isinstance(val, Mapping):
            return cls(**{k: v for k, v in val.items() if k in cls.__dataclass_fields__})
        raise TypeError("invalid sub-evidence")

    return BrokerEvidenceManifest(
        source_name=data.get("source_name", ""),
        official_documentation=_sub(OfficialDocumentationEvidence, data.get("official_documentation")),
        receipt_batch=_sub(ReconciledReceiptBatchEvidence, data.get("receipt_batch")),
        payout_window=_sub(EffectivePayoutWindow, data.get("payout_window")),
        provenance_sha256_valid=data.get("provenance_sha256_valid", False),
        holdout_frozen_intact=data.get("holdout_frozen_intact", False),
        synthetic_data_present=data.get("synthetic_data_present", False),
        notes=tuple(data.get("notes", ()) or ()),
    )


# =====================================================================
# INTEGRACAO READ-ONLY COM IMPORTER / RECONCILER / GATE
# =====================================================================


def build_receipt_batch_evidence(
    importer: BrokerReceiptImporter,
    reconciliation_report: Mapping[str, Any],
    *,
    min_reconciled_count: int = MIN_RECONCILED_RECEIPTS,
    min_reconciled_rate: float = 0.0,
    synthetic_or_mock: bool = False,
) -> ReconciledReceiptBatchEvidence:
    """Deriva a evidencia (b) a partir de um BrokerReceiptImporter e do relatorio do SettlementReconciler.

    Estritamente leitura: nao modifica importer nem relatorio.
    """
    accepted = len(importer.records)
    conflicting = int(reconciliation_report.get("conflicting_count", 0) or 0)
    issues = reconciliation_report.get("issue_counts", {}) or {}
    dup = int(issues.get("DUPLICATE_RECORD", 0) or 0)
    direction_div = int(issues.get("DIRECTION_DIVERGENCE", 0) or 0)
    critical = max(conflicting, dup, direction_div)
    return ReconciledReceiptBatchEvidence(
        imported_via_broker_receipt_importer=True,
        reconciled_via_settlement_reconciler=True,
        importer_accepted_count=accepted,
        reconciled_count=int(reconciliation_report.get("reconciled_count", 0) or 0),
        total_evaluated_records=int(reconciliation_report.get("total_records", 0) or 0),
        critical_conflict_count=critical,
        min_reconciled_count=min_reconciled_count,
        min_reconciled_rate=min_reconciled_rate,
        synthetic_or_mock=bool(synthetic_or_mock),
    )


def import_and_reconcile_receipt_batch(
    raw_receipts: Sequence[Mapping[str, Any] | str | bytes],
    internal_records: Sequence[Mapping[str, Any]],
    *,
    source_origin: str,
    synthetic_or_mock: bool = False,
) -> tuple[ReconciledReceiptBatchEvidence, dict[str, Any], dict[str, Any]]:
    """Importa recibos offline via BrokerReceiptImporter e concilia via SettlementReconciler.

    Nao faz chamadas de rede nem conexao com corretora. Os registros internos sao
    copiados antes da conciliacao (nao-destrutivo).
    """
    importer = BrokerReceiptImporter()
    statuses: dict[str, int] = {}
    for raw in raw_receipts:
        res = importer.import_receipt(raw, source_origin=source_origin)
        statuses[str(res.get("status"))] = statuses.get(str(res.get("status")), 0) + 1
    snapshot = [dict(r) for r in internal_records]
    report = SettlementReconciler().reconcile(snapshot, receipts=list(importer.records))
    batch = build_receipt_batch_evidence(importer, report, synthetic_or_mock=synthetic_or_mock)
    import_summary = {
        "submitted": len(raw_receipts),
        "accepted": len(importer.records),
        "status_counts": statuses,
        "live_broker_connection_enabled": LIVE_BROKER_CONNECTION_ENABLED,
    }
    return batch, report, import_summary


def evaluate_manifest_with_reopening_gate(
    manifest: BrokerEvidenceManifest | Mapping[str, Any],
    reconciliation_report: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Combina o validador de evidencia com o research_reopening_gate (fail-closed).

    O resultado combinado so e elegivel (offline) se AMBOS aprovarem. O gate de
    reabertura nunca e usado para liberar execucao.
    """
    evidence = validate_broker_evidence_manifest(manifest)
    if isinstance(manifest, Mapping):
        try:
            m_obj: BrokerEvidenceManifest | None = _manifest_from_mapping(manifest)
        except (TypeError, ValueError):
            m_obj = None
    else:
        m_obj = manifest if isinstance(manifest, BrokerEvidenceManifest) else None

    docs_ok = bool(evidence["checks"].get("official_documentation", False))
    if reconciliation_report is not None:
        gate = evaluate_from_reconciliation_report(
            reconciliation_report,
            source_name=evidence["source_name"] or "UNKNOWN_SOURCE",
            official_broker_docs_verified=docs_ok,
            provenance_sha256_valid=bool(m_obj.provenance_sha256_valid) if m_obj else False,
            holdout_frozen_intact=bool(m_obj.holdout_frozen_intact) if m_obj else False,
            synthetic_data_present=bool(m_obj.synthetic_data_present) if m_obj else True,
        )
    else:
        batch = m_obj.receipt_batch if m_obj else None
        if isinstance(batch, Mapping):
            batch = ReconciledReceiptBatchEvidence(**{k: v for k, v in batch.items() if k in ReconciledReceiptBatchEvidence.__dataclass_fields__})
        gate = evaluate_reopening_gate(
            ReopeningGateInput(
                source_name=evidence["source_name"] or "UNKNOWN_SOURCE",
                official_broker_docs_verified=docs_ok,
                reconciled_receipt_count=int(batch.reconciled_count) if isinstance(batch, ReconciledReceiptBatchEvidence) and _is_strict_int(batch.reconciled_count) else 0,
                total_evaluated_records=int(batch.total_evaluated_records) if isinstance(batch, ReconciledReceiptBatchEvidence) and _is_strict_int(batch.total_evaluated_records) else 0,
                conflict_receipt_count=int(batch.critical_conflict_count) if isinstance(batch, ReconciledReceiptBatchEvidence) and _is_strict_int(batch.critical_conflict_count) else 0,
                provenance_sha256_valid=bool(m_obj.provenance_sha256_valid) if m_obj else False,
                holdout_frozen_intact=bool(m_obj.holdout_frozen_intact) if m_obj else False,
                synthetic_data_present=bool(m_obj.synthetic_data_present) if m_obj else True,
            )
        )

    combined_ok = bool(evidence["evidence_complete"]) and gate["status"] == STATUS_ELIGIBLE_OFFLINE_ONLY
    core = {
        "status": STATUS_ELIGIBLE_OFFLINE_ONLY if combined_ok else STATUS_BLOCKED_AGUARDAR,
        "decision": STATUS_ELIGIBLE_OFFLINE_ONLY if combined_ok else "AGUARDAR",
        "can_reopen_directional_research": combined_ok,
        "offline_review_only": True,
        "live_execution_authorized": False,
        "real_orders": REAL_ORDERS,
        "evidence_validation": evidence,
        "reopening_gate": gate,
        "guardrails": _guardrails_snapshot(),
    }
    return {**core, "audit_sha256": _canonical_sha256(core)}


# =====================================================================
# BASELINE ATUAL XGLOBAL (SEM INVENTAR EVIDENCIA)
# =====================================================================

_TF_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000}


def audit_union_obs_settlement_sync(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Auditoria read-only de sincronizacao de entrada/expiracao em union_obs.json."""
    n = len(records)
    mid_candle = 0
    due_misaligned = 0
    offsets: list[int] = []
    missing_trade_id = 0
    for r in records:
        decided = r.get("decided_at_ms")
        bucket = r.get("bucket_ms")
        due = r.get("due_at_ms")
        tf_ms = _TF_MS.get(str(r.get("timeframe")))
        if _is_strict_int(decided) and _is_strict_int(bucket):
            offsets.append(int(decided) - int(bucket))
            if decided != bucket:
                mid_candle += 1
        if _is_strict_int(due) and _is_strict_int(bucket) and tf_ms:
            if (int(due) - int(bucket)) % tf_ms != 0:
                due_misaligned += 1
        if r.get("trade_id") is None and r.get("operation_id") is None:
            missing_trade_id += 1
    offsets_sorted = sorted(offsets)
    median = None
    if offsets_sorted:
        m = len(offsets_sorted) // 2
        median = float(offsets_sorted[m]) if len(offsets_sorted) % 2 else (offsets_sorted[m - 1] + offsets_sorted[m]) / 2.0
    return {
        "n_records": n,
        "mid_candle_entries": mid_candle,
        "mid_candle_entry_rate": round(mid_candle / n, 6) if n else None,
        "due_at_misaligned": due_misaligned,
        "due_at_misaligned_rate": round(due_misaligned / n, 6) if n else None,
        "entry_offset_ms_mean": round(sum(offsets) / len(offsets), 3) if offsets else None,
        "entry_offset_ms_median": median,
        "entry_offset_ms_min": min(offsets) if offsets else None,
        "entry_offset_ms_max": max(offsets) if offsets else None,
        "missing_broker_operation_id": missing_trade_id,
    }


def build_current_xglobal_manifest(
    union_obs_records: Sequence[Mapping[str, Any]],
    *,
    provenance_sha256_valid: bool,
    holdout_frozen_intact: bool,
) -> tuple[BrokerEvidenceManifest, dict[str, Any]]:
    """Monta o manifesto do baseline atual da XGlobal a partir de fatos observados.

    Nao inventa URL, recibos nem payout: a documentacao oficial e registrada como
    ausente (XGLOBAL_DOCUMENTATION_STATUS), os recibos sao conciliados com lote vazio
    e o payout e registrado como o valor hipotetico assumido (0.80) nao verificado.
    """
    importer = BrokerReceiptImporter()  # nenhum recibo oficial disponivel
    snapshot = [dict(r) for r in union_obs_records]
    report = SettlementReconciler().reconcile(snapshot, receipts=list(importer.records))
    batch = build_receipt_batch_evidence(importer, report)
    docs_available = bool(XGLOBAL_DOCUMENTATION_STATUS.get("private_trade_api_documented"))
    manifest = BrokerEvidenceManifest(
        source_name="XGLOBAL_OTC_PUBLIC_FEED",
        official_documentation=OfficialDocumentationEvidence(
            reference_url=None,
            verified=docs_available,
            covers_historical_feed_rules=False,
            covers_settlement_rules=False,
        ),
        receipt_batch=batch,
        payout_window=EffectivePayoutWindow(
            payout_min=ASSUMED_DEFAULT_PAYOUT,
            payout_max=ASSUMED_DEFAULT_PAYOUT,
            effective_fee_or_slippage=None,
            observed_window_start_ms=None,
            observed_window_end_ms=None,
            n_observations=0,
            source_reference=None,
            payout_verified=False,
            assumed_default_payout=True,
        ),
        provenance_sha256_valid=bool(provenance_sha256_valid),
        holdout_frozen_intact=bool(holdout_frozen_intact),
        synthetic_data_present=False,
        notes=(
            "XGLOBAL_DOCUMENTATION_MISSING",
            "PAYOUT_0_80_IS_HYPOTHETICAL_ASSUMPTION_NOT_BROKER_VERIFIED",
        ),
    )
    return manifest, report


# =====================================================================
# CICLOS 114-116 — SENSIBILIDADE DE BREAKEVEN (PAYOUT x CUSTO x DIVERGENCIA)
# =====================================================================

DEFAULT_PAYOUT_GRID: tuple[float, ...] = (0.70, 0.75, 0.80, 0.82, 0.85)
DEFAULT_COST_GRID: tuple[float, ...] = (0.00, 0.01, 0.02, 0.03)
DEFAULT_DIVERGENCE_GRID: tuple[float, ...] = (0.00, 0.01, 0.02, 0.05, 0.10)


def required_breakeven_win_rate(payout: float, cost: float = 0.0, divergence: float = 0.0) -> float | None:
    """Win rate exigido para EV = 0.

    Modelo: stake 1; vitoria rende +p, derrota perde -1; custo/spread/taxa c pago
    por operacao. Breakeven base = (1 + c) / (1 + p).
    Penalidade conservadora de divergencia de liquidacao d: uma fracao d das
    operacoes tem liquidacao divergente e e tratada como perda do resultado
    registrado, logo WR_exigido = base / (1 - d). Para d >= 1 nao existe win rate
    finito que compense (retorna None).
    """
    if not (_is_finite_number(payout) and 0.0 < float(payout) <= 2.0):
        raise ValueError("INVALID_PAYOUT")
    if not (_is_finite_number(cost) and 0.0 <= float(cost) < 1.0):
        raise ValueError("INVALID_COST")
    if not (_is_finite_number(divergence) and 0.0 <= float(divergence) <= 1.0):
        raise ValueError("INVALID_DIVERGENCE")
    base = (1.0 + float(cost)) / (1.0 + float(payout))
    d = float(divergence)
    if d >= 1.0:
        return None
    return base / (1.0 - d)


def build_breakeven_sensitivity_matrix(
    *,
    payouts: Sequence[float] = DEFAULT_PAYOUT_GRID,
    costs: Sequence[float] = DEFAULT_COST_GRID,
    divergences: Sequence[float] = DEFAULT_DIVERGENCE_GRID,
    observed_win_rates: Mapping[str, float] | None = None,
    observed_sync_divergence: float | None = None,
) -> dict[str, Any]:
    """Matriz deterministica payout x custo x divergencia do win rate exigido."""
    observed = dict(observed_win_rates or {})
    best_observed = max(observed.values()) if observed else None
    rows: list[dict[str, Any]] = []
    div_list = list(divergences)
    if observed_sync_divergence is not None and observed_sync_divergence not in div_list:
        div_list.append(float(observed_sync_divergence))
    for p in payouts:
        for c in costs:
            for d in div_list:
                req = required_breakeven_win_rate(p, c, d)
                row: dict[str, Any] = {
                    "payout": float(p),
                    "cost": float(c),
                    "divergence": float(d),
                    "required_win_rate": None if req is None else round(req, 6),
                    "required_win_rate_pct": None if req is None else round(100.0 * req, 4),
                    "observed_historical_sync_divergence": observed_sync_divergence is not None and math.isclose(float(d), float(observed_sync_divergence)),
                }
                if best_observed is not None:
                    row["best_observed_large_sample_win_rate"] = round(float(best_observed), 6)
                    row["gap_best_observed_minus_required"] = None if req is None else round(float(best_observed) - req, 6)
                    row["best_observed_reaches_required"] = False if req is None else bool(best_observed >= req)
                rows.append(row)
    return {
        "model": "required_wr = ((1 + c) / (1 + p)) / (1 - d); d >= 1 => undefined",
        "payouts": [float(x) for x in payouts],
        "costs": [float(x) for x in costs],
        "divergences": [float(x) for x in div_list],
        "observed_win_rates": {k: float(v) for k, v in observed.items()},
        "n_cells": len(rows),
        "cells_reached_by_best_observed": sum(1 for r in rows if r.get("best_observed_reaches_required")),
        "rows": rows,
    }


def verify_minimal_frozen_baseline_profile() -> dict[str, Any]:
    """Confirma que MINIMAL_FROZEN_BASELINE pula todos os REMOVE_FROM_EXPERIMENTAL_PATH por padrao."""
    removed = sorted(n for n, m in PIPELINE_MODULE_CLASSIFICATION.items() if m["classification"] == "REMOVE_FROM_EXPERIMENTAL_PATH")
    default = resolve_offline_experimental_modules()
    legacy = resolve_offline_experimental_modules(include_removed=True)
    default_skips_all_removed = set(removed).issubset(set(default["skipped_modules"])) and not (set(removed) & set(default["active_modules"]))
    legacy_includes_removed = set(removed).issubset(set(legacy["active_modules"]))
    ok = (
        default["experimental_profile"] == EXPERIMENTAL_PROFILE_MINIMAL_FROZEN
        and default["include_removed"] is False
        and default_skips_all_removed
        and legacy["experimental_profile"] == EXPERIMENTAL_PROFILE_LEGACY_FULL
        and legacy_includes_removed
    )
    return {
        "passed": ok,
        "default_profile": default["experimental_profile"],
        "default_active_modules": list(default["active_modules"]),
        "default_skipped_modules": list(default["skipped_modules"]),
        "removed_modules": removed,
        "default_skips_all_removed": default_skips_all_removed,
        "legacy_profile_opt_in": legacy["experimental_profile"],
        "legacy_includes_removed": legacy_includes_removed,
    }



# =====================================================================
# CICLOS 124-126 — PIPELINE DE EVIDENCIAS E DIVERGENCIAS INDIVIDUAIS
# =====================================================================
# Extensao aditiva: nenhuma funcao dos Ciclos 111-120 foi alterada.

from datetime import datetime, timezone  # noqa: E402

DIVERGENCE_DIMENSIONS: tuple[str, ...] = (
    "signal_timestamp",
    "entry_timestamp",
    "reference_price",
    "expiration_timestamp",
    "settlement_timestamp",
    "financial_result",
)

DIM_CONSISTENT = "CONSISTENT"
DIM_DIVERGENT = "DIVERGENT"
DIM_MISSING_BROKER = "BROKER_FIELD_MISSING"
DIM_MISSING_INTERNAL = "INTERNAL_FIELD_MISSING"
DIM_NO_RECEIPT = "BROKER_RECEIPT_MISSING"

EVIDENCE_VALID = "VALID_EVIDENCE"
EVIDENCE_REJECTED = "REJECTED_INCOMPLETE_OR_UNVERIFIED"

REASON_EV_NO_RECEIPT = "BROKER_RECEIPT_MISSING"
REASON_EV_MISSING_FIELD = "REQUIRED_FIELD_MISSING"
REASON_EV_PROVENANCE = "SHA256_PROVENANCE_MISSING_OR_INVALID"
REASON_EV_SYNTHETIC = "SYNTHETIC_OR_MOCK_FLAG"
REASON_EV_DIVERGENCE = "DIVERGENCE_PRESENT"
REASON_EV_NOT_RECONCILED = "NOT_RECONCILED_BY_SETTLEMENT_RECONCILER"
REASON_EV_NO_BROKER_OP_ID = "BROKER_OPERATION_ID_MISSING"


def _iso_to_ms(value: Any) -> int | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return int(round(dt.astimezone(timezone.utc).timestamp() * 1000))


def _sha256_of_raw(raw: Any) -> str | None:
    if isinstance(raw, bytes):
        return hashlib.sha256(raw).hexdigest()
    if isinstance(raw, str):
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
    if isinstance(raw, Mapping):
        return hashlib.sha256(json.dumps(dict(raw), sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
    return None


def _norm_outcome(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip().upper()
    if s in ("WIN", "WON", "GANHO", "VITORIA"):
        return "WIN"
    if s in ("LOSS", "LOST", "PERDA", "LOSE"):
        return "LOSS"
    if s in ("DRAW", "TIE", "EMPATE", "REFUND"):
        return "DRAW"
    return s or None


@dataclass(frozen=True)
class IndividualDivergenceRecord:
    """Divergencias de um registro nas 6 dimensoes exigidas."""

    record_id: str
    operation_key: str
    symbol: str | None
    timeframe: str | None
    broker_receipt_present: bool
    broker_receipt_sha256: str | None
    dimensions: Mapping[str, Mapping[str, Any]]
    divergent_dimensions: tuple[str, ...]
    unverifiable_dimensions: tuple[str, ...]
    missing_required_fields: tuple[str, ...]
    synthetic_or_mock: bool
    reconciliation_status: str | None
    evidence_status: str
    evidence_rejection_reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["dimensions"] = {k: dict(v) for k, v in self.dimensions.items()}
        for k in ("divergent_dimensions", "unverifiable_dimensions", "missing_required_fields", "evidence_rejection_reasons"):
            d[k] = list(d[k])
        return d


@dataclass(frozen=True)
class DivergenceAuditReport:
    n_records: int
    n_broker_receipts_matched: int
    valid_evidence_count: int
    rejected_evidence_count: int
    dimension_status_counts: Mapping[str, Mapping[str, int]]
    records_with_any_divergence: int
    records_with_unverifiable_dimension: int
    records: tuple[IndividualDivergenceRecord, ...]
    provenance_ledger: tuple[Mapping[str, Any], ...] = ()
    status: str = STATUS_BLOCKED_AGUARDAR
    decision: str = "AGUARDAR"
    mode: str = EVIDENCE_MODE
    real_orders: int = REAL_ORDERS

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_records": self.n_records,
            "n_broker_receipts_matched": self.n_broker_receipts_matched,
            "valid_evidence_count": self.valid_evidence_count,
            "rejected_evidence_count": self.rejected_evidence_count,
            "valid_evidence_fraction": f"{self.valid_evidence_count}/{self.n_records}",
            "dimension_status_counts": {k: dict(v) for k, v in self.dimension_status_counts.items()},
            "records_with_any_divergence": self.records_with_any_divergence,
            "records_with_unverifiable_dimension": self.records_with_unverifiable_dimension,
            "records": [r.to_dict() for r in self.records],
            "provenance_ledger": [dict(p) for p in self.provenance_ledger],
            "status": self.status,
            "decision": self.decision,
            "mode": self.mode,
            "real_orders": self.real_orders,
            "guardrails": _guardrails_snapshot(),
        }


def _dim(internal: Any, broker: Any, status: str, detail: str | None = None, delta: Any = None) -> dict[str, Any]:
    return {"internal": internal, "broker": broker, "status": status, "delta": delta, "detail": detail}


def _compare_ts(internal: Any, broker: Any, tol_ms: int, receipt_present: bool, label: str) -> dict[str, Any]:
    if not receipt_present:
        return _dim(internal, None, DIM_NO_RECEIPT, f"{label}: sem recibo oficial da corretora")
    if not _is_strict_int(internal):
        return _dim(internal, broker, DIM_MISSING_INTERNAL, f"{label}: campo interno ausente")
    if not _is_strict_int(broker):
        return _dim(internal, broker, DIM_MISSING_BROKER, f"{label}: recibo nao informa este horario")
    delta = int(internal) - int(broker)
    ok = abs(delta) <= tol_ms
    return _dim(internal, broker, DIM_CONSISTENT if ok else DIM_DIVERGENT, None, delta)


def build_individual_divergence_record(
    rec: Mapping[str, Any],
    receipt: Mapping[str, Any] | None,
    *,
    index: int = 0,
    reconciliation_status: str | None = None,
    time_tol_ms: int = 2_000,
    price_tol_bps: float = 2.0,
    pnl_tol: float = 1e-6,
    batch_provenance_valid: bool = True,
    synthetic_or_mock: bool = False,
) -> IndividualDivergenceRecord:
    rec_id = str(rec.get("id", rec.get("operation_id", f"row_{index}")))
    op_key = str(rec.get("operation_id") or rec.get("trade_id") or rec_id).strip()
    present = receipt is not None
    rc = dict(receipt) if receipt is not None else {}

    signal_ts = rec.get("signal_ts_ms", rec.get("decided_at_ms"))
    entry_ts = rec.get("entry_ts_ms", rec.get("decided_at_ms"))
    ref_price = rec.get("reference_price", rec.get("entry_close"))
    expiration_ts = rec.get("expiration_ts_ms", rec.get("due_at_ms"))
    settlement_ts = rec.get("settlement_ts_ms", rec.get("settled_at_ms"))

    dims: dict[str, dict[str, Any]] = {}
    # 1. Horario do sinal: o recibo so pode confirmar se trouxer signal_ts_ms / signal_time_utc.
    broker_signal = rc.get("signal_ts_ms") if rc.get("signal_ts_ms") is not None else _iso_to_ms(rc.get("signal_time_utc"))
    dims["signal_timestamp"] = _compare_ts(signal_ts, broker_signal, time_tol_ms, present, "signal_timestamp")
    # 2. Horario da entrada vs execucao oficial.
    broker_entry = rc.get("entry_ts_ms") if rc.get("entry_ts_ms") is not None else _iso_to_ms(rc.get("execution_time_utc"))
    dims["entry_timestamp"] = _compare_ts(entry_ts, broker_entry, time_tol_ms, present, "entry_timestamp")
    # 3. Preco de referencia vs preco de execucao da corretora.
    broker_price = rc.get("execution_price")
    if not present:
        dims["reference_price"] = _dim(ref_price, None, DIM_NO_RECEIPT, "reference_price: sem recibo oficial")
    elif not _is_finite_number(ref_price) or float(ref_price) <= 0:
        dims["reference_price"] = _dim(ref_price, broker_price, DIM_MISSING_INTERNAL, "reference_price interno ausente")
    elif not _is_finite_number(broker_price) or float(broker_price) <= 0:
        dims["reference_price"] = _dim(ref_price, broker_price, DIM_MISSING_BROKER, "execution_price do recibo ausente")
    else:
        bps = (float(ref_price) - float(broker_price)) / float(broker_price) * 10_000.0
        dims["reference_price"] = _dim(ref_price, broker_price, DIM_CONSISTENT if abs(bps) <= price_tol_bps else DIM_DIVERGENT, None, round(bps, 6))
    # 4. Horario de expiracao.
    broker_exp = rc.get("expiration_ts_ms") if rc.get("expiration_ts_ms") is not None else _iso_to_ms(rc.get("expiration_time_utc"))
    dims["expiration_timestamp"] = _compare_ts(expiration_ts, broker_exp, time_tol_ms, present, "expiration_timestamp")
    # 5. Horario de liquidacao.
    broker_settle = rc.get("settlement_ts_ms") if rc.get("settlement_ts_ms") is not None else _iso_to_ms(rc.get("settlement_time_utc"))
    dims["settlement_timestamp"] = _compare_ts(settlement_ts, broker_settle, time_tol_ms, present, "settlement_timestamp")
    # 6. Resultado financeiro: resultado (WIN/LOSS/DRAW) e, quando ambos existem, PnL.
    int_outcome = _norm_outcome(rec.get("result", rec.get("recorded_outcome")))
    broker_outcome = _norm_outcome(rc.get("official_outcome"))
    int_pnl = rec.get("financial_result", rec.get("realized_pnl"))
    broker_pnl = rc.get("financial_result", rc.get("settled_pnl"))
    if not present:
        dims["financial_result"] = _dim(int_outcome, None, DIM_NO_RECEIPT, "financial_result: sem recibo oficial")
    elif int_outcome is None:
        dims["financial_result"] = _dim(int_outcome, broker_outcome, DIM_MISSING_INTERNAL, "resultado interno ausente")
    elif broker_outcome is None:
        dims["financial_result"] = _dim(int_outcome, broker_outcome, DIM_MISSING_BROKER, "official_outcome do recibo ausente")
    else:
        mismatch = int_outcome != broker_outcome
        detail = None
        if _is_finite_number(int_pnl) and _is_finite_number(broker_pnl) and abs(float(int_pnl) - float(broker_pnl)) > pnl_tol:
            mismatch = True
            detail = "PNL_MISMATCH"
        dims["financial_result"] = _dim(
            {"outcome": int_outcome, "pnl": int_pnl},
            {"outcome": broker_outcome, "pnl": broker_pnl},
            DIM_DIVERGENT if mismatch else DIM_CONSISTENT,
            detail,
        )

    divergent = tuple(k for k in DIVERGENCE_DIMENSIONS if dims[k]["status"] == DIM_DIVERGENT)
    unverifiable = tuple(k for k in DIVERGENCE_DIMENSIONS if dims[k]["status"] in (DIM_MISSING_BROKER, DIM_MISSING_INTERNAL, DIM_NO_RECEIPT))

    missing_fields: list[str] = []
    for name, val in (
        ("signal_ts_ms", signal_ts),
        ("entry_ts_ms", entry_ts),
        ("reference_price", ref_price),
        ("expiration_ts_ms", expiration_ts),
        ("settlement_ts_ms", settlement_ts),
        ("result", int_outcome),
    ):
        if val is None:
            missing_fields.append(name)

    receipt_sha = rc.get("content_sha256") if present else None
    synth = bool(synthetic_or_mock) or bool(rec.get("synthetic") or rec.get("is_mock") or rec.get("synthetic_or_mock")) or bool(
        rc.get("synthetic") or rc.get("is_mock") or rc.get("synthetic_or_mock")
    )

    rej: list[str] = []
    if not present:
        rej.append(REASON_EV_NO_RECEIPT)
    if rec.get("trade_id") is None and rec.get("operation_id") is None and rec.get("broker_operation_id") is None:
        rej.append(REASON_EV_NO_BROKER_OP_ID)
    if missing_fields:
        rej.append(REASON_EV_MISSING_FIELD)
    if not present or not is_valid_sha256(receipt_sha) or not batch_provenance_valid:
        rej.append(REASON_EV_PROVENANCE)
    if synth:
        rej.append(REASON_EV_SYNTHETIC)
    if divergent:
        rej.append(REASON_EV_DIVERGENCE)
    if unverifiable and present:
        rej.append("DIMENSION_UNVERIFIABLE")
    if present and reconciliation_status is not None and reconciliation_status != "RECONCILED":
        rej.append(REASON_EV_NOT_RECONCILED)
    rej = list(dict.fromkeys(rej))

    return IndividualDivergenceRecord(
        record_id=rec_id,
        operation_key=op_key,
        symbol=rec.get("symbol"),
        timeframe=rec.get("timeframe"),
        broker_receipt_present=present,
        broker_receipt_sha256=receipt_sha if isinstance(receipt_sha, str) else None,
        dimensions=dims,
        divergent_dimensions=divergent,
        unverifiable_dimensions=unverifiable,
        missing_required_fields=tuple(missing_fields),
        synthetic_or_mock=synth,
        reconciliation_status=reconciliation_status,
        evidence_status=EVIDENCE_VALID if not rej else EVIDENCE_REJECTED,
        evidence_rejection_reasons=tuple(rej),
    )


def _receipt_to_mapping(r: Any) -> dict[str, Any]:
    """Converte recibo em mapping, preservando campos extras do payload bruto original
    (ex.: signal_ts_ms, expiration_ts_ms, financial_result) sem alterar o recibo."""
    if hasattr(r, "to_dict"):
        d = dict(r.to_dict())
        raw = getattr(r, "raw_payload_json", None)
    else:
        d = dict(r)
        raw = d.get("raw_payload_json")
    if isinstance(raw, str) and raw.strip():
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, Mapping):
            for k, v in payload.items():
                d.setdefault(k, v)
    return d


def generate_individual_divergence_report(
    internal_records: Sequence[Mapping[str, Any]],
    receipts: Sequence[Any] = (),
    *,
    reconciliation_report: Mapping[str, Any] | None = None,
    provenance_ledger: Sequence[Mapping[str, Any]] = (),
    batch_provenance_valid: bool = True,
    synthetic_or_mock: bool = False,
    time_tol_ms: int = 2_000,
    price_tol_bps: float = 2.0,
) -> DivergenceAuditReport:
    """Relatorio individual (por registro) das 6 dimensoes. Estritamente read-only."""
    receipt_map: dict[str, dict[str, Any]] = {}
    for r in receipts:
        rd = _receipt_to_mapping(r)
        op = str(rd.get("operation_id") or "").strip()
        if op and op not in receipt_map:
            receipt_map[op] = rd
    recon_status: dict[str, str] = {}
    if reconciliation_report is not None:
        for d in reconciliation_report.get("records", []) or []:
            recon_status[str(d.get("record_id"))] = str(d.get("status"))

    out: list[IndividualDivergenceRecord] = []
    matched = 0
    counts: dict[str, dict[str, int]] = {k: {} for k in DIVERGENCE_DIMENSIONS}
    for i, rec in enumerate(internal_records):
        rec_id = str(rec.get("id", rec.get("operation_id", f"row_{i}")))
        op_key = str(rec.get("operation_id") or rec.get("trade_id") or rec_id).strip()
        receipt = receipt_map.get(op_key)
        if receipt is not None:
            matched += 1
        item = build_individual_divergence_record(
            rec,
            receipt,
            index=i,
            reconciliation_status=recon_status.get(rec_id),
            time_tol_ms=time_tol_ms,
            price_tol_bps=price_tol_bps,
            batch_provenance_valid=batch_provenance_valid,
            synthetic_or_mock=synthetic_or_mock,
        )
        for k in DIVERGENCE_DIMENSIONS:
            st = item.dimensions[k]["status"]
            counts[k][st] = counts[k].get(st, 0) + 1
        out.append(item)

    valid = sum(1 for r in out if r.evidence_status == EVIDENCE_VALID)
    n = len(out)
    return DivergenceAuditReport(
        n_records=n,
        n_broker_receipts_matched=matched,
        valid_evidence_count=valid,
        rejected_evidence_count=n - valid,
        dimension_status_counts=counts,
        records_with_any_divergence=sum(1 for r in out if r.divergent_dimensions),
        records_with_unverifiable_dimension=sum(1 for r in out if r.unverifiable_dimensions),
        records=tuple(out),
        provenance_ledger=tuple(dict(p) for p in provenance_ledger),
        status=STATUS_ELIGIBLE_OFFLINE_ONLY if (n > 0 and valid >= MIN_RECONCILED_RECEIPTS and valid == n) else STATUS_BLOCKED_AGUARDAR,
    )


class EvidencePipelineRunner:
    """Pipeline offline de importacao + conciliacao + divergencias individuais.

    Preserva proveniencia: SHA-256 de cada documento e de cada recibo submetido,
    e SHA-256 do lote. Nunca inventa recibos; lote vazio => 0 evidencias validas.
    """

    def __init__(self, *, source_origin: str, time_tol_ms: int = 2_000, price_tol_bps: float = 2.0) -> None:
        self.source_origin = source_origin
        self.time_tol_ms = time_tol_ms
        self.price_tol_bps = price_tol_bps

    def run(
        self,
        internal_records: Sequence[Mapping[str, Any]],
        raw_receipts: Sequence[Mapping[str, Any] | str | bytes] = (),
        *,
        documents: Sequence[Mapping[str, Any]] = (),
        synthetic_or_mock: bool = False,
        manifest_context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        ledger: list[dict[str, Any]] = []
        provenance_ok = True
        for j, doc in enumerate(documents):
            content = doc.get("content")
            actual = _sha256_of_raw(content)
            declared = doc.get("sha256")
            match = actual is not None and (declared is None or (is_valid_sha256(declared) and str(declared).lower() == actual))
            if not match:
                provenance_ok = False
            ledger.append({
                "kind": "document",
                "index": j,
                "name": doc.get("name"),
                "sha256": actual,
                "declared_sha256": declared,
                "provenance_valid": bool(match),
            })

        importer = BrokerReceiptImporter()
        statuses: dict[str, int] = {}
        batch_hashes: list[str] = []
        for j, raw in enumerate(raw_receipts):
            h = _sha256_of_raw(raw)
            if h is not None:
                batch_hashes.append(h)
            res = importer.import_receipt(raw, source_origin=self.source_origin)
            st = str(res.get("status"))
            statuses[st] = statuses.get(st, 0) + 1
            ledger.append({
                "kind": "receipt",
                "index": j,
                "submitted_sha256": h,
                "import_status": st,
                "accepted": st == "ACCEPTED",
            })
        batch_sha = hashlib.sha256("".join(batch_hashes).encode("ascii")).hexdigest()
        ledger.append({"kind": "receipt_batch", "submitted": len(raw_receipts), "batch_sha256": batch_sha})

        snapshot = [dict(r) for r in internal_records]
        report = SettlementReconciler().reconcile(
            snapshot, receipts=list(importer.records), time_tol_ms=self.time_tol_ms, price_tol_bps=self.price_tol_bps
        )
        batch = build_receipt_batch_evidence(importer, report, synthetic_or_mock=synthetic_or_mock)
        divergence = generate_individual_divergence_report(
            snapshot,
            list(importer.records),
            reconciliation_report=report,
            provenance_ledger=ledger,
            batch_provenance_valid=provenance_ok,
            synthetic_or_mock=synthetic_or_mock,
            time_tol_ms=self.time_tol_ms,
            price_tol_bps=self.price_tol_bps,
        )
        gate = evaluate_from_reconciliation_report(report, source_name=self.source_origin)
        manifest_eval = None
        if manifest_context is not None:
            manifest_eval = evaluate_manifest_with_reopening_gate(manifest_context, report)
        valid = divergence.valid_evidence_count
        core = {
            "mode": EVIDENCE_MODE,
            "source_origin": self.source_origin,
            "import_summary": {
                "submitted": len(raw_receipts),
                "accepted": len(importer.records),
                "status_counts": statuses,
                "receipt_batch_sha256": batch_sha,
            },
            "provenance_ledger": ledger,
            "provenance_valid": provenance_ok,
            "receipt_batch_evidence": asdict(batch),
            "reconciliation": {k: report[k] for k in ("total_records", "reconciled_count", "partially_reconciled_count", "conflicting_count", "unverified_count", "issue_counts", "original_data_mutated")},
            "divergence_report": divergence.to_dict(),
            "valid_evidence_count": valid,
            "reopening_gate_status": gate["status"],
            "reopening_gate_audit_sha256": gate.get("audit_sha256"),
            "manifest_evaluation": None if manifest_eval is None else {k: manifest_eval[k] for k in ("status", "decision", "can_reopen_directional_research")},
            "status": STATUS_BLOCKED_AGUARDAR if (valid < MIN_RECONCILED_RECEIPTS or gate["status"] == STATUS_BLOCKED_AGUARDAR or not provenance_ok) else STATUS_ELIGIBLE_OFFLINE_ONLY,
            "decision": "AGUARDAR",
            "live_execution_authorized": False,
            "real_orders": REAL_ORDERS,
            "guardrails": _guardrails_snapshot(),
        }
        if core["status"] != STATUS_BLOCKED_AGUARDAR:
            core["decision"] = "AGUARDAR"  # pipeline nunca decide operar; elegibilidade e apenas para revisao offline
        return {**core, "pipeline_sha256": _canonical_sha256(core)}


def run_evidence_reconciliation_pipeline(
    internal_records: Sequence[Mapping[str, Any]],
    raw_receipts: Sequence[Mapping[str, Any] | str | bytes] = (),
    *,
    source_origin: str,
    documents: Sequence[Mapping[str, Any]] = (),
    synthetic_or_mock: bool = False,
    manifest_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return EvidencePipelineRunner(source_origin=source_origin).run(
        internal_records,
        raw_receipts,
        documents=documents,
        synthetic_or_mock=synthetic_or_mock,
        manifest_context=manifest_context,
    )
