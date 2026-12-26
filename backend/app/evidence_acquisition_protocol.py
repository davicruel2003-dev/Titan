"""Ciclos 131-133: Protocolo de aquisicao de evidencias documentais da XGlobal.

Conteudo:
  1. build_xglobal_documentation_request_package: pacote tecnico de solicitacao com os
     8 documentos obrigatorios, SEM presumir endpoints, formatos de API ou
     funcionalidades da XGlobal (a forma de entrega e deixada a criterio da corretora).
  2. ReceivedBrokerDocument + verify_received_documents_checklist: checklist automatizado
     por documento (presenca, proveniencia SHA-256, origem oficial verificada, timestamp
     de captura, formato/integridade, ausencia de flag sintetica/placeholder, escopo).
  3. generate_document_pending_report: relatorio de pendencias por documento com status
     MISSING | INVALID_PROVENANCE | UNVERIFIED | RECEIVED_VERIFIED.
  4. integrate_document_protocol_with_evidence_gate: integra o relatorio ao
     broker_evidence_manifest / research_reopening_gate (fail-closed -> BLOCKED_AGUARDAR).

Nenhum documento, URL, recibo ou SHA-256 e inventado. No baseline atual da XGlobal
nenhum documento foi recebido: 8/8 MISSING e status BLOCKED_AGUARDAR.

Travas: REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, LIVE_COLLECTION_ENABLED=False,
LIVE_BROKER_CONNECTION_ENABLED=False, SYNTHETIC_DATA=PROHIBITED,
MARTINGALE=1.0x_HARD_BLOCKED, HOLDOUT=FROZEN_AND_UNTOUCHED.
Modulo estritamente offline: nao envia solicitacoes, nao faz rede, nao conecta a corretora.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
from typing import Any, Iterable, Mapping, Sequence

from .broker_evidence_manifest import (
    BrokerEvidenceManifest,
    classify_reference,
    evaluate_manifest_with_reopening_gate,
    is_valid_sha256,
    validate_broker_evidence_manifest,
)
from .research_reopening_gate import STATUS_BLOCKED_AGUARDAR, STATUS_ELIGIBLE_OFFLINE_ONLY

REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
HOLDOUT_STATUS: str = "FROZEN_AND_UNTOUCHED"
PROTOCOL_MODE: str = "OFFLINE_DIAGNOSTIC_ONLY"

DOC_OFFICIAL_PRICE_HISTORY = "official_price_history"
DOC_EXPIRATION_RULES = "expiration_rules"
DOC_SETTLEMENT_RULES = "settlement_rules"
DOC_OPERATION_IDENTIFIERS = "operation_identifiers"
DOC_ENTRY_SETTLEMENT_TIMESTAMPS = "entry_and_settlement_timestamps"
DOC_PAYOUT_HISTORY = "payout_history"
DOC_COSTS_AND_FEES = "costs_and_fees"
DOC_DIVERGENCE_POLICY = "divergence_policy"

REQUIRED_DOCUMENT_IDS: tuple[str, ...] = (
    DOC_OFFICIAL_PRICE_HISTORY,
    DOC_EXPIRATION_RULES,
    DOC_SETTLEMENT_RULES,
    DOC_OPERATION_IDENTIFIERS,
    DOC_ENTRY_SETTLEMENT_TIMESTAMPS,
    DOC_PAYOUT_HISTORY,
    DOC_COSTS_AND_FEES,
    DOC_DIVERGENCE_POLICY,
)

DOCUMENT_TITLES_PT: dict[str, str] = {
    DOC_OFFICIAL_PRICE_HISTORY: "Historico oficial de precos",
    DOC_EXPIRATION_RULES: "Regras de expiracao",
    DOC_SETTLEMENT_RULES: "Regras de liquidacao",
    DOC_OPERATION_IDENTIFIERS: "Identificadores de operacoes",
    DOC_ENTRY_SETTLEMENT_TIMESTAMPS: "Timestamps de entrada e liquidacao",
    DOC_PAYOUT_HISTORY: "Historico de payout",
    DOC_COSTS_AND_FEES: "Custos e taxas",
    DOC_DIVERGENCE_POLICY: "Politica de divergencias",
}

# Conteudo minimo solicitado por documento (o que precisa estar coberto, nao COMO a
# corretora entrega). Nenhuma mencao a endpoint ou funcionalidade presumida.
DOCUMENT_REQUESTED_CONTENT: dict[str, tuple[str, ...]] = {
    DOC_OFFICIAL_PRICE_HISTORY: (
        "Serie historica oficial de precos dos ativos OTC utilizados, com indicacao da fonte e do fuso horario.",
        "Descricao de como o preco e formado/publicado e se ha revisoes posteriores.",
    ),
    DOC_EXPIRATION_RULES: (
        "Regras que definem o instante de expiracao de cada operacao (inicio da contagem, duracoes permitidas).",
        "Tratamento de expiracoes em feriados, manutencao ou indisponibilidade.",
    ),
    DOC_SETTLEMENT_RULES: (
        "Regra oficial que determina WIN/LOSS/DRAW a partir do preco de entrada e do preco de liquidacao.",
        "Fonte de preco usada na liquidacao e tratamento de empate.",
    ),
    DOC_OPERATION_IDENTIFIERS: (
        "Identificador unico de cada operacao atribuido pela corretora.",
        "Forma de relacionar o identificador ao registro do cliente/exportacao disponivel.",
    ),
    DOC_ENTRY_SETTLEMENT_TIMESTAMPS: (
        "Timestamp oficial de abertura/entrada da operacao.",
        "Timestamp oficial de liquidacao, com precisao e fuso horario declarados.",
    ),
    DOC_PAYOUT_HISTORY: (
        "Historico de payout por ativo e periodo.",
        "Regras de alteracao de payout e momento em que o payout fica travado para a operacao.",
    ),
    DOC_COSTS_AND_FEES: (
        "Custos, taxas, spreads ou encargos aplicaveis por operacao.",
        "Condicoes de saque/deposito que afetem o resultado liquido, se existirem.",
    ),
    DOC_DIVERGENCE_POLICY: (
        "Politica oficial para contestacao/correcao de divergencias de preco, horario ou resultado.",
        "Prazos, canal e criterios de decisao de disputas.",
    ),
}

STATUS_MISSING = "MISSING"
STATUS_INVALID_PROVENANCE = "INVALID_PROVENANCE"
STATUS_UNVERIFIED = "UNVERIFIED"
STATUS_RECEIVED_VERIFIED = "RECEIVED_VERIFIED"
DOCUMENT_STATUSES: tuple[str, ...] = (
    STATUS_MISSING,
    STATUS_INVALID_PROVENANCE,
    STATUS_UNVERIFIED,
    STATUS_RECEIVED_VERIFIED,
)

REASON_DOC_MISSING = "DOCUMENT_NOT_RECEIVED"
REASON_SHA_MISSING = "PROVENANCE_SHA256_MISSING"
REASON_SHA_INVALID = "PROVENANCE_SHA256_INVALID"
REASON_SHA_MISMATCH = "PROVENANCE_SHA256_MISMATCH_WITH_CONTENT"
REASON_SYNTHETIC = "SYNTHETIC_OR_PLACEHOLDER_DOCUMENT"
REASON_REFERENCE_PLACEHOLDER = "SOURCE_REFERENCE_PLACEHOLDER_OR_UNVERIFIABLE"
REASON_ORIGIN = "OFFICIAL_ORIGIN_NOT_VERIFIED"
REASON_CAPTURE_TS = "CAPTURE_TIMESTAMP_MISSING_OR_INVALID"
REASON_FORMAT = "FORMAT_NOT_DECLARED_OR_UNSUPPORTED"
REASON_INTEGRITY = "INTEGRITY_CHECK_FAILED"
REASON_SCOPE = "SCOPE_COVERAGE_INCOMPLETE"
REASON_UNKNOWN_DOC = "UNKNOWN_DOCUMENT_ID"
REASON_DUPLICATE_DOC = "DUPLICATE_DOCUMENT_ID"

ACCEPTED_FORMATS: tuple[str, ...] = ("pdf", "csv", "json", "xlsx", "html", "txt", "xml", "zip", "png", "jpg", "jpeg")

CHECKLIST_ITEMS: tuple[str, ...] = (
    "presence",
    "provenance_sha256",
    "official_origin_verified",
    "capture_timestamp",
    "format_and_integrity",
    "no_synthetic_or_placeholder",
    "scope_coverage",
)


def guardrails_snapshot() -> dict[str, Any]:
    return {
        "REAL_ORDERS": REAL_ORDERS,
        "LIVE_EXECUTION": LIVE_EXECUTION,
        "HOLDOUT": HOLDOUT_STATUS,
        "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
        "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
        "SYNTHETIC_DATA": SYNTHETIC_DATA,
        "MARTINGALE": MARTINGALE,
    }


def canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _strict_positive_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _content_bytes(content: Any) -> bytes | None:
    if content is None:
        return None
    if isinstance(content, bytes):
        return content
    if isinstance(content, str):
        return content.encode("utf-8")
    return None


# =====================================================================
# 1. PACOTE TECNICO DE SOLICITACAO
# =====================================================================


def build_xglobal_documentation_request_package(
    *,
    broker_name: str = "XGlobal",
    request_reference: str = "TITAN-CYCLES-131-133-XGLOBAL-DOC-REQUEST",
) -> dict[str, Any]:
    """Pacote tecnico de solicitacao de documentacao (nao enviado por este modulo).

    Nao presume endpoints, formatos de API, autenticacao ou funcionalidades da
    corretora: pede o conteudo documental e deixa o meio de entrega a criterio dela.
    """
    items = []
    for idx, doc_id in enumerate(REQUIRED_DOCUMENT_IDS, start=1):
        items.append(
            {
                "item_number": idx,
                "document_id": doc_id,
                "title_pt": DOCUMENT_TITLES_PT[doc_id],
                "requested_content": list(DOCUMENT_REQUESTED_CONTENT[doc_id]),
                "acceptance_requirements": [
                    "Origem oficial da corretora identificavel e verificavel.",
                    "Conteudo integro com SHA-256 calculado no recebimento e registrado.",
                    "Data/hora de captura ou recebimento registrada.",
                    "Formato legivel e verificavel.",
                    "Cobertura explicita do escopo solicitado.",
                    "Nao aceito: material sintetico, placeholder, rascunho ou sem proveniencia.",
                ],
                "delivery_channel": "BROKER_DISCRETION_NOT_PRESUMED",
                "assumed_api_endpoint": None,
            }
        )
    core = {
        "mode": PROTOCOL_MODE,
        "request_reference": request_reference,
        "broker_name": broker_name,
        "purpose": (
            "Obter documentacao oficial verificavel para avaliar, em modo offline, se a pesquisa "
            "direcional pode ser reaberta. Nenhuma ordem real e nenhuma conexao ao vivo e solicitada."
        ),
        "api_endpoints_presumed": False,
        "api_capabilities_presumed": False,
        "delivery_channel_presumed": False,
        "requested_documents": items,
        "n_requested_documents": len(items),
        "general_requirements": [
            "Indicar a origem oficial de cada documento (publicacao oficial, comunicado ou resposta formal da corretora).",
            "Informar fuso horario e precisao dos timestamps.",
            "Informar versao/data de vigencia das regras.",
            "Nao e necessario fornecer credenciais, tokens ou acesso a contas.",
        ],
        "request_sent": False,
        "sending_requires_user_authorization": True,
        "decision": "AGUARDAR",
        "guardrails": guardrails_snapshot(),
    }
    return {**core, "package_sha256": canonical_sha256(core)}


# =====================================================================
# 2. CHECKLIST AUTOMATIZADO DE DOCUMENTOS RECEBIDOS
# =====================================================================


@dataclass(frozen=True)
class ReceivedBrokerDocument:
    """Documento recebido da corretora (declarativo). content e opcional para checar integridade."""

    document_id: str
    received: bool = True
    content_sha256: str | None = None
    content: Any = None
    official_origin_verified: bool = False
    source_reference: str | None = None
    captured_at_ms: int | None = None
    file_format: str | None = None
    integrity_verified: bool = False
    synthetic_or_placeholder: bool = False
    scope_covered: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("content", None)
        return d

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "ReceivedBrokerDocument":
        kwargs = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**kwargs)


def _coerce_doc(doc: Any) -> ReceivedBrokerDocument | None:
    if isinstance(doc, ReceivedBrokerDocument):
        return doc
    if isinstance(doc, Mapping):
        try:
            return ReceivedBrokerDocument.from_mapping(doc)
        except TypeError:
            return None
    return None


def evaluate_received_document(doc: ReceivedBrokerDocument | Mapping[str, Any] | None, document_id: str | None = None) -> dict[str, Any]:
    """Avalia um documento contra o checklist e atribui um dos 4 status."""
    d = _coerce_doc(doc) if doc is not None else None
    doc_id = document_id or (d.document_id if d else None)
    checks = {k: False for k in CHECKLIST_ITEMS}
    reasons: list[str] = []

    if d is None or d.received is not True:
        reasons.append(REASON_DOC_MISSING)
        return {
            "document_id": doc_id,
            "title_pt": DOCUMENT_TITLES_PT.get(doc_id or "", None),
            "status": STATUS_MISSING,
            "checks": checks,
            "reasons": reasons,
            "content_sha256": None,
        }

    checks["presence"] = True
    provenance_reasons: list[str] = []
    unverified_reasons: list[str] = []

    declared = d.content_sha256
    sha_ok = False
    if declared is None or (isinstance(declared, str) and not declared.strip()):
        provenance_reasons.append(REASON_SHA_MISSING)
    elif not is_valid_sha256(declared):
        provenance_reasons.append(REASON_SHA_INVALID)
    else:
        sha_ok = True
        raw = _content_bytes(d.content)
        if raw is not None and hashlib.sha256(raw).hexdigest() != str(declared).strip().lower():
            provenance_reasons.append(REASON_SHA_MISMATCH)
            sha_ok = False
    checks["provenance_sha256"] = sha_ok

    if d.synthetic_or_placeholder is not False:
        provenance_reasons.append(REASON_SYNTHETIC)
    ref_placeholder = False
    if d.source_reference is not None:
        cls = classify_reference(d.source_reference)
        if not (cls.get("present") and cls.get("https") and not cls.get("placeholder")):
            provenance_reasons.append(REASON_REFERENCE_PLACEHOLDER)
            ref_placeholder = True
    checks["no_synthetic_or_placeholder"] = d.synthetic_or_placeholder is False and not ref_placeholder

    if d.official_origin_verified is not True:
        unverified_reasons.append(REASON_ORIGIN)
    checks["official_origin_verified"] = d.official_origin_verified is True

    ts_ok = _strict_positive_int(d.captured_at_ms)
    if not ts_ok:
        unverified_reasons.append(REASON_CAPTURE_TS)
    checks["capture_timestamp"] = ts_ok

    fmt = str(d.file_format or "").strip().lower().lstrip(".")
    fmt_ok = fmt in ACCEPTED_FORMATS
    integ_ok = d.integrity_verified is True
    if not fmt_ok or not integ_ok:
        unverified_reasons.append(REASON_FORMAT if not fmt_ok else REASON_INTEGRITY)
    checks["format_and_integrity"] = fmt_ok and integ_ok

    if d.scope_covered is not True:
        unverified_reasons.append(REASON_SCOPE)
    checks["scope_coverage"] = d.scope_covered is True

    if provenance_reasons:
        status = STATUS_INVALID_PROVENANCE
    elif unverified_reasons:
        status = STATUS_UNVERIFIED
    else:
        status = STATUS_RECEIVED_VERIFIED
    reasons = provenance_reasons + unverified_reasons
    return {
        "document_id": doc_id,
        "title_pt": DOCUMENT_TITLES_PT.get(doc_id or "", None),
        "status": status,
        "checks": checks,
        "reasons": reasons,
        "content_sha256": str(declared).strip().lower() if sha_ok else None,
    }


def _index_documents(received: Iterable[ReceivedBrokerDocument | Mapping[str, Any]] | Mapping[str, Any] | None) -> tuple[dict[str, Any], list[str], list[str]]:
    by_id: dict[str, Any] = {}
    unknown: list[str] = []
    duplicates: list[str] = []
    if received is None:
        return by_id, unknown, duplicates
    items: list[Any]
    if isinstance(received, Mapping):
        items = []
        for k, v in received.items():
            d = _coerce_doc(v)
            if d is None and isinstance(v, Mapping):
                d = None
            if isinstance(v, Mapping) and "document_id" not in v:
                v = {**v, "document_id": k}
            items.append(v if not isinstance(v, ReceivedBrokerDocument) else v)
    else:
        items = list(received)
    for raw in items:
        d = _coerce_doc(raw)
        did = d.document_id if d is not None else (raw.get("document_id") if isinstance(raw, Mapping) else None)
        if did not in REQUIRED_DOCUMENT_IDS:
            unknown.append(str(did))
            continue
        if did in by_id:
            duplicates.append(str(did))
            continue
        by_id[did] = d if d is not None else raw
    return by_id, unknown, duplicates


def verify_received_documents_checklist(
    received: Iterable[ReceivedBrokerDocument | Mapping[str, Any]] | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Checklist automatizado dos 8 documentos obrigatorios."""
    by_id, unknown, duplicates = _index_documents(received)
    rows = []
    for doc_id in REQUIRED_DOCUMENT_IDS:
        row = evaluate_received_document(by_id.get(doc_id), doc_id)
        if doc_id in duplicates:
            row = {**row, "status": STATUS_INVALID_PROVENANCE, "reasons": list(row["reasons"]) + [REASON_DUPLICATE_DOC]}
        rows.append(row)
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in DOCUMENT_STATUSES}
    all_verified = counts[STATUS_RECEIVED_VERIFIED] == len(REQUIRED_DOCUMENT_IDS) and not unknown
    core = {
        "mode": PROTOCOL_MODE,
        "checklist_items": list(CHECKLIST_ITEMS),
        "required_document_ids": list(REQUIRED_DOCUMENT_IDS),
        "documents": rows,
        "status_counts": counts,
        "verified_fraction": f"{counts[STATUS_RECEIVED_VERIFIED]}/{len(REQUIRED_DOCUMENT_IDS)}",
        "unknown_document_ids": unknown,
        "duplicate_document_ids": duplicates,
        "all_documents_received_verified": all_verified,
        "status": STATUS_ELIGIBLE_OFFLINE_ONLY if all_verified else STATUS_BLOCKED_AGUARDAR,
        "decision": "AGUARDAR",
        "real_orders": REAL_ORDERS,
        "live_execution_authorized": False,
        "guardrails": guardrails_snapshot(),
    }
    return {**core, "checklist_sha256": canonical_sha256(core)}


# =====================================================================
# 3. RELATORIO DE PENDENCIAS POR DOCUMENTO
# =====================================================================


def generate_document_pending_report(
    received: Iterable[ReceivedBrokerDocument | Mapping[str, Any]] | Mapping[str, Any] | None = None,
    *,
    broker_name: str = "XGlobal",
) -> dict[str, Any]:
    """Relatorio de pendencias por documento (status exato de cada um dos 8)."""
    checklist = verify_received_documents_checklist(received)
    pending = []
    for row in checklist["documents"]:
        pending.append(
            {
                "document_id": row["document_id"],
                "title_pt": row["title_pt"],
                "status": row["status"],
                "pending": row["status"] != STATUS_RECEIVED_VERIFIED,
                "failed_checks": [k for k, v in row["checks"].items() if not v],
                "reasons": list(row["reasons"]),
                "next_action": (
                    "Nenhuma pendencia documental."
                    if row["status"] == STATUS_RECEIVED_VERIFIED
                    else "Solicitar/obter documento oficial da corretora e registrar proveniencia SHA-256."
                    if row["status"] == STATUS_MISSING
                    else "Rejeitar documento atual; exigir original oficial com SHA-256 integro e sem flag sintetica/placeholder."
                    if row["status"] == STATUS_INVALID_PROVENANCE
                    else "Verificar origem oficial, timestamp de captura, formato/integridade e cobertura de escopo."
                ),
            }
        )
    n_pending = sum(1 for p in pending if p["pending"])
    core = {
        "mode": PROTOCOL_MODE,
        "broker_name": broker_name,
        "per_document": pending,
        "status_by_document": {p["document_id"]: p["status"] for p in pending},
        "n_required": len(REQUIRED_DOCUMENT_IDS),
        "n_pending": n_pending,
        "n_received_verified": len(REQUIRED_DOCUMENT_IDS) - n_pending,
        "received_verified_fraction": f"{len(REQUIRED_DOCUMENT_IDS) - n_pending}/{len(REQUIRED_DOCUMENT_IDS)}",
        "unknown_document_ids": checklist["unknown_document_ids"],
        "status": STATUS_BLOCKED_AGUARDAR if n_pending or checklist["unknown_document_ids"] else STATUS_ELIGIBLE_OFFLINE_ONLY,
        "decision": "AGUARDAR",
        "checklist_sha256": checklist["checklist_sha256"],
        "guardrails": guardrails_snapshot(),
    }
    return {**core, "report_sha256": canonical_sha256(core)}


def current_xglobal_received_documents() -> list[ReceivedBrokerDocument]:
    """Baseline atual: nenhum documento oficial da XGlobal foi recebido."""
    return []


# =====================================================================
# 4. INTEGRACAO COM broker_evidence_manifest / research_reopening_gate
# =====================================================================


def integrate_document_protocol_with_evidence_gate(
    manifest: BrokerEvidenceManifest | Mapping[str, Any],
    received: Iterable[ReceivedBrokerDocument | Mapping[str, Any]] | Mapping[str, Any] | None = None,
    reconciliation_report: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Combina checklist documental (8 itens) + manifesto de evidencia + gate de reabertura.

    Fail-closed: qualquer documento pendente adiciona motivo explicito
    XGLOBAL_DOCUMENT_<ID>_<STATUS> e mantem BLOCKED_AGUARDAR. Mesmo com 8/8
    verificados, o resultado depende do manifesto e do gate; nunca autoriza execucao.
    """
    pending = generate_document_pending_report(received)
    evidence = validate_broker_evidence_manifest(manifest)
    combined = evaluate_manifest_with_reopening_gate(manifest, reconciliation_report)

    doc_reasons = [
        f"XGLOBAL_DOCUMENT_{p['document_id'].upper()}_{p['status']}"
        for p in pending["per_document"]
        if p["pending"]
    ]
    if pending["unknown_document_ids"]:
        doc_reasons.append(REASON_UNKNOWN_DOC)

    reasons = list(doc_reasons)
    for r in evidence.get("blocking_reasons", []):
        if r not in reasons:
            reasons.append(r)
    for r in combined.get("blocking_reasons", []) or []:
        if r not in reasons:
            reasons.append(r)

    docs_ok = pending["status"] != STATUS_BLOCKED_AGUARDAR
    passed = (
        docs_ok
        and evidence.get("status") == STATUS_ELIGIBLE_OFFLINE_ONLY
        and combined.get("status") == STATUS_ELIGIBLE_OFFLINE_ONLY
    )
    core = {
        "mode": PROTOCOL_MODE,
        "status": STATUS_ELIGIBLE_OFFLINE_ONLY if passed else STATUS_BLOCKED_AGUARDAR,
        "decision": "AGUARDAR",
        "can_reopen_directional_research": False,
        "document_protocol_status": pending["status"],
        "documents_received_verified_fraction": pending["received_verified_fraction"],
        "document_status_by_id": pending["status_by_document"],
        "evidence_manifest_status": evidence.get("status"),
        "reopening_gate_combined_status": combined.get("status"),
        "reopening_gate_audit_sha256": combined.get("audit_sha256"),
        "blocking_reasons": reasons,
        "document_pending_report_sha256": pending["report_sha256"],
        "live_execution_authorized": False,
        "real_orders": REAL_ORDERS,
        "guardrails": guardrails_snapshot(),
    }
    return {**core, "integration_sha256": canonical_sha256(core)}
