"""TITAN VISION AI — Front D: XGlobal Unblock, 1:1 Reconciliation, Microstructure Infra,
Isolated Neon Staging Harness & Prospective Validation Ledger.

Strictly offline, fail-closed, zero duplication of Front B / Front C / existing protocols.
Guardrails hard-locked:
  REAL_ORDERS=0, LIVE_EXECUTION="DISABLED", HOLDOUT="FROZEN_AND_UNTOUCHED",
  LIVE_COLLECTION_ENABLED=False, LIVE_BROKER_CONNECTION_ENABLED=False,
  SYNTHETIC_DATA="PROHIBITED", MARTINGALE="1.0x_HARD_BLOCKED",
  OPERATIONAL_DECISION="AGUARDAR".
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .broker_evidence_manifest import (
    MIN_RECONCILED_RECEIPTS,
    verify_minimal_frozen_baseline_profile,
)
from .candles import Candle
from .evidence_acquisition_protocol import REQUIRED_DOCUMENT_IDS
from .front_b_predictive_intelligence import (
    DECISION_ABSTAIN,
    OPERATIONAL_DECISION as FRONT_B_DECISION,
    SUPPORTED_TIMEFRAMES,
)
from .front_c_edge_discovery import (
    MicrostructureFeedContract,
    TickQuoteRecord,
    validate_microstructure_feed,
)
from .frontier_signal_investigation import (
    apply_multiple_testing_corrections,
    moving_block_bootstrap_ev_lcb,
)
from .neon_persistence_guard import (
    NeonPersistenceConfig,
    NeonPersistenceLifecycle,
    SnapshotMetrics,
    ensure_snapshot_schema,
    redact_credentials,
    restore_sqlite_guarded,
    save_snapshot_guarded,
    sqlite_integrity_ok,
)
from .prospective_validation_protocol import DEV_CUTOFF_MS
from .store import Store

# ---------------------------------------------------------------------------
# Hard-locked Governance & Safety Constants
# ---------------------------------------------------------------------------

FRONT_D_MODE: str = "OFFLINE_INFRASTRUCTURE_ONLY"
REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
HOLDOUT: str = "FROZEN_AND_UNTOUCHED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
OPERATIONAL_DECISION: str = "AGUARDAR"

DEFAULT_PAYOUT: float = 0.80
BREAKEVEN_WR_AT_80: float = 1.0 / (1.0 + DEFAULT_PAYOUT)  # 0.555555...
GENESIS_HASH: str = "0" * 64

ALLOWED_OFFICIAL_ORIGINS: frozenset[str] = frozenset(
    {
        "OFFICIAL_BROKER_EXPORT",
        "OFFICIAL_BROKER_API_STATEMENT",
        "SIGNED_BROKER_RECEIPT",
    }
)

FORBIDDEN_ORIGIN_TOKENS: tuple[str, ...] = (
    "SYNTHETIC",
    "DEMO",
    "MOCK",
    "SIMULATED",
    "FAKE",
    "TEST_ONLY",
    "UNVERIFIED",
)

ALLOWED_PROVENANCE_ORIGINS: frozenset[str] = frozenset(
    {
        "LEGITIMATE_MARKET_FEED",
        "OFFICIAL_BROKER_FEED",
        "LICENSED_HISTORICAL_TICK_VENDOR",
    }
)

# ---------------------------------------------------------------------------
# Pillar 1: XGlobal Technical Blockers Matrix & Complementary Request
# ---------------------------------------------------------------------------

XGLOBAL_TECHNICAL_REQUIREMENTS: tuple[dict[str, Any], ...] = (
    {
        "id": "api_technical_documentation",
        "index": 1,
        "title_pt": "Documentação técnica oficial da API",
        "title_en": "Official API Technical Documentation",
        "evidence_protocol_ref": "official_price_history",
        "required_artifacts": (
            "Manual/OpenAPI oficial com versionamento",
            "Política de autenticação, rate limits e códigos de erro",
            "Hash SHA-256 e timestamp de captura do documento oficial",
        ),
    },
    {
        "id": "api_token_specification",
        "index": 2,
        "title_pt": "Especificação oficial do API Token",
        "title_en": "Official API Token Specification",
        "evidence_protocol_ref": "operation_identifiers",
        "required_artifacts": (
            "Escopos suportados (prioridade absoluta para escopo read-only)",
            "Formato de envio (header/assinatura), expiração e rotação",
            "Confirmação de isolamento entre conta demo e conta real",
        ),
    },
    {
        "id": "authorized_endpoints_and_methods",
        "index": 3,
        "title_pt": "Endpoints e métodos oficialmente autorizados",
        "title_en": "Officially Authorized Endpoints and Methods",
        "evidence_protocol_ref": "divergence_policy",
        "required_artifacts": (
            "Lista oficial de endpoints somente leitura para histórico e recibos",
            "Restrições contratuais de uso automatizado e limites de consulta",
        ),
    },
    {
        "id": "operation_record_format",
        "index": 4,
        "title_pt": "Formato oficial dos registros de operações",
        "title_en": "Official Operation Record Format",
        "evidence_protocol_ref": "entry_and_settlement_timestamps",
        "required_artifacts": (
            "Schema completo JSON/CSV dos recibos exportados",
            "Definição de fuso horário (UTC/epoch ms) e precisão decimal",
        ),
    },
    {
        "id": "official_broker_operation_id",
        "index": 5,
        "title_pt": "Identificadores oficiais broker_operation_id",
        "title_en": "Official broker_operation_id Identifiers",
        "evidence_protocol_ref": "operation_identifiers",
        "required_artifacts": (
            "Garantia de unicidade global e imutabilidade do broker_operation_id",
            "Vinculação auditável com recibo/extrato da corretora",
        ),
    },
    {
        "id": "official_open_and_settlement_prices",
        "index": 6,
        "title_pt": "Preços oficiais de abertura e liquidação",
        "title_en": "Official Open and Settlement Prices",
        "evidence_protocol_ref": "settlement_rules",
        "required_artifacts": (
            "Regra de formação do preço oficial de entrada e fechamento/expiração",
            "Critério de arredondamento e fonte oficial para ativos OTC",
        ),
    },
    {
        "id": "payout_costs_and_settlement_rules",
        "index": 7,
        "title_pt": "Payout efetivo, custos e regras de liquidação",
        "title_en": "Effective Payout, Costs, and Settlement Rules",
        "evidence_protocol_ref": "payout_history",
        "required_artifacts": (
            "Regra de liquidação de empate (DOJI/DRAW), taxas, spread e slippage",
            "Histórico verificável de payout efetivo por ativo e janela horária",
        ),
    },
    {
        "id": "quotes_ticks_and_bid_ask_availability",
        "index": 8,
        "title_pt": "Disponibilidade oficial de cotações, ticks e bid/ask",
        "title_en": "Official Availability of Quotes, Ticks, and Bid/Ask",
        "evidence_protocol_ref": "expiration_rules",
        "required_artifacts": (
            "Confirmação se existem ticks reais, bid/ask, spread e profundidade",
            "Timestamp de origem do servidor e licença de armazenamento histórico",
        ),
    },
)

RECEIPT_REJECTION_CRITERIA: tuple[dict[str, str], ...] = (
    {
        "code": "MISSING_BROKER_OPERATION_ID",
        "description": "Recibo sem identificador oficial imutável broker_operation_id.",
    },
    {
        "code": "SYNTHETIC_OR_DEMO_ORIGIN_FORBIDDEN",
        "description": "Recibo oriundo de conta demo, simulação, mock ou dado sintético.",
    },
    {
        "code": "DUPLICATE_BROKER_OPERATION_ID",
        "description": "Identificador broker_operation_id repetido no lote de conciliação.",
    },
    {
        "code": "INVALID_TIMESTAMPS_OR_EXPIRY_BEFORE_ENTRY",
        "description": "Timestamps ausentes, não inteiros ou expiração <= entrada.",
    },
    {
        "code": "INCONSISTENT_OR_NON_POSITIVE_PRICES",
        "description": "Preço oficial de abertura ou liquidação ausente, não finito ou <= 0.",
    },
    {
        "code": "INVALID_PAYOUT_OR_COSTS",
        "description": "Payout fora de (0, 2.0] ou custos negativos / não finitos.",
    },
    {
        "code": "OFFICIAL_RESULT_INCONSISTENT_WITH_PRICES",
        "description": "Resultado oficial incompatível com direção, preço de abertura e liquidação.",
    },
    {
        "code": "NON_ONE_TO_ONE_CORRESPONDENCE",
        "description": "Ausência de correspondência exata 1:1 com sinal emitido pelo TITAN.",
    },
)


def _is_valid_sha256(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
        return True
    except ValueError:
        return False


def _is_forbidden_origin(origin: str) -> bool:
    upper = (origin or "").strip().upper()
    if not upper:
        return True
    return any(tok in upper for tok in FORBIDDEN_ORIGIN_TOKENS)


def build_xglobal_technical_matrix(
    received_docs: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the auditable 8-requirement XGlobal technical matrix (zero invented endpoints)."""
    provided = received_docs or {}
    rows: list[dict[str, Any]] = []
    verified_count = 0

    for req in XGLOBAL_TECHNICAL_REQUIREMENTS:
        req_id = req["id"]
        doc = provided.get(req_id)
        if not doc:
            status = "MISSING_EXTERNAL"
            reasons = ["DOCUMENT_NOT_RECEIVED_FROM_XGLOBAL"]
        else:
            reasons = []
            origin = str(doc.get("origin", ""))
            sha = doc.get("sha256", "")
            captured_ms = doc.get("captured_at_ms")
            if _is_forbidden_origin(origin) or bool(doc.get("is_synthetic", False)):
                reasons.append("SYNTHETIC_OR_UNVERIFIED_ORIGIN")
            if not _is_valid_sha256(sha):
                reasons.append("PROVENANCE_SHA256_MISSING_OR_INVALID")
            if not isinstance(captured_ms, int) or captured_ms <= 0:
                reasons.append("CAPTURE_TIMESTAMP_MISSING_OR_INVALID")
            if not bool(doc.get("verified_official", False)):
                reasons.append("OFFICIAL_VERIFICATION_PENDING")
            status = "RECEIVED_VERIFIED" if not reasons else "REJECTED_INCOMPLETE"
            if status == "RECEIVED_VERIFIED":
                verified_count += 1

        rows.append(
            {
                "index": req["index"],
                "id": req_id,
                "title_pt": req["title_pt"],
                "title_en": req["title_en"],
                "evidence_protocol_ref": req["evidence_protocol_ref"],
                "required_artifacts": list(req["required_artifacts"]),
                "status": status,
                "reasons": reasons,
            }
        )

    total = len(XGLOBAL_TECHNICAL_REQUIREMENTS)
    ready = verified_count == total
    return {
        "matrix_version": "front_d_v1",
        "broker": "XGlobal",
        "total_requirements": total,
        "verified_count": verified_count,
        "missing_count": total - verified_count,
        "progress_label": f"{verified_count}/{total}",
        "evidence_protocol_document_count": len(REQUIRED_DOCUMENT_IDS),
        "invented_endpoints_count": 0,
        "live_broker_connection_enabled": LIVE_BROKER_CONNECTION_ENABLED,
        "status": "READY_FOR_INTEGRATION_REVIEW" if ready else "BLOCKED_AGUARDAR",
        "operational_decision": OPERATIONAL_DECISION,
        "requirements": rows,
        "receipt_rejection_criteria": [dict(c) for c in RECEIPT_REJECTION_CRITERIA],
    }


def build_complementary_technical_request_pt_en() -> dict[str, Any]:
    """Generate PT/EN complementary technical request templates for manual sending to XGlobal."""
    items_pt = "\n".join(
        f"{r['index']}. {r['title_pt']}: " + "; ".join(r["required_artifacts"]) + "."
        for r in XGLOBAL_TECHNICAL_REQUIREMENTS
    )
    items_en = "\n".join(
        f"{r['index']}. {r['title_en']}: " + "; ".join(r["required_artifacts"]) + "."
        for r in XGLOBAL_TECHNICAL_REQUIREMENTS
    )
    body_pt = (
        "Assunto: Solicitação Técnica Complementar — Documentação Oficial de API, "
        "Recibos Auditáveis e Especificação de Cotações (Somente Leitura)\n\n"
        "Prezados,\n\n"
        "Para fins exclusivos de auditoria técnica, conciliação 1:1 de operações históricas e "
        "validação estatística offline (sem execução automatizada de ordens reais), solicitamos "
        "o envio dos seguintes artefatos oficiais da XGlobal:\n\n"
        f"{items_pt}\n\n"
        "Requisitos de integridade:\n"
        "- Todos os recibos devem conter identificador oficial único (broker_operation_id), "
        "timestamps em UTC/epoch ms, preço oficial de abertura, preço oficial de liquidação, "
        "resultado oficial, payout efetivo e eventuais custos.\n"
        "- Não utilizaremos dados de conta demo ou simulados como evidência oficial.\n"
        "- Confirmar disponibilidade de credenciais estritamente read-only.\n"
    )
    body_en = (
        "Subject: Complementary Technical Request — Official API Documentation, "
        "Auditable Operation Receipts, and Market Quote Specification (Read-Only)\n\n"
        "Hello XGlobal Technical Support,\n\n"
        "Strictly for offline technical audit, 1:1 historical operation reconciliation, and "
        "statistical validation (with zero automated live order execution), we formally request "
        "the following official documentation and specifications:\n\n"
        f"{items_en}\n\n"
        "Integrity requirements:\n"
        "- Operation receipts must include a unique official identifier (broker_operation_id), "
        "UTC/epoch ms timestamps, official open and settlement prices, official outcome, "
        "effective payout, and any applicable costs/fees.\n"
        "- Demo or simulated records will not be accepted as official evidence.\n"
        "- Please confirm availability of strictly read-only API scopes.\n"
    )
    return {
        "auto_send_enabled": False,
        "requires_human_dispatch": True,
        "invented_endpoints_count": 0,
        "live_broker_connection_enabled": LIVE_BROKER_CONNECTION_ENABLED,
        "requirements_covered": len(XGLOBAL_TECHNICAL_REQUIREMENTS),
        "pt": body_pt,
        "en": body_en,
    }


# ---------------------------------------------------------------------------
# Pillar 2: Auditable 1:1 Operation Reconciliation Engine
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TitanSignalRecord:
    """Signal emitted by TITAN for auditable 1:1 broker reconciliation."""

    signal_id: str
    original_timestamp_ms: int
    symbol: str
    timeframe: str
    predicted_direction: str
    entry_timestamp_ms: int
    expected_expiry_ms: int
    local_entry_price: float
    local_exit_price: float
    local_result: str


@dataclass(frozen=True)
class OfficialBrokerReceipt:
    """Official broker operation receipt (never synthetic or demo)."""

    broker_operation_id: str
    signal_id: str
    symbol: str
    timeframe: str
    direction: str
    entry_timestamp_ms: int
    open_price: float
    expiry_timestamp_ms: int
    official_settlement_price: float
    official_result: str
    payout: float
    costs: float = 0.0
    origin: str = "OFFICIAL_BROKER_EXPORT"


@dataclass(frozen=True)
class ReconciliationItem:
    """Per-operation 1:1 reconciliation audit result."""

    signal_id: str | None
    broker_operation_id: str | None
    status: str
    reasons: tuple[str, ...]
    entry_time_diff_ms: int | None = None
    expiry_time_diff_ms: int | None = None
    open_price_rel_diff: float | None = None
    settlement_price_rel_diff: float | None = None
    net_return: float | None = None


def _expected_result_from_prices(direction: str, open_price: float, settlement_price: float) -> str:
    d = direction.strip().upper()
    if math.isclose(settlement_price, open_price, rel_tol=0.0, abs_tol=1e-12):
        return "DRAW"
    if d == "CALL":
        return "WIN" if settlement_price > open_price else "LOSS"
    if d == "PUT":
        return "WIN" if settlement_price < open_price else "LOSS"
    return "INVALID_DIRECTION"


def evaluate_receipt_rejection_criteria(receipt: OfficialBrokerReceipt) -> list[str]:
    """Evaluate a single broker receipt against fail-closed completeness and integrity rules."""
    reasons: list[str] = []
    if not isinstance(receipt.broker_operation_id, str) or not receipt.broker_operation_id.strip():
        reasons.append("MISSING_BROKER_OPERATION_ID")
    if (
        _is_forbidden_origin(receipt.origin)
        or receipt.origin.strip().upper() not in ALLOWED_OFFICIAL_ORIGINS
    ):
        reasons.append("SYNTHETIC_OR_DEMO_ORIGIN_FORBIDDEN")
    if (
        not isinstance(receipt.entry_timestamp_ms, int)
        or not isinstance(receipt.expiry_timestamp_ms, int)
        or receipt.entry_timestamp_ms <= 0
        or receipt.expiry_timestamp_ms <= receipt.entry_timestamp_ms
    ):
        reasons.append("INVALID_TIMESTAMPS_OR_EXPIRY_BEFORE_ENTRY")
    if (
        not math.isfinite(receipt.open_price)
        or not math.isfinite(receipt.official_settlement_price)
        or receipt.open_price <= 0.0
        or receipt.official_settlement_price <= 0.0
    ):
        reasons.append("INCONSISTENT_OR_NON_POSITIVE_PRICES")
    if (
        not math.isfinite(receipt.payout)
        or not math.isfinite(receipt.costs)
        or receipt.payout <= 0.0
        or receipt.payout > 2.0
        or receipt.costs < 0.0
    ):
        reasons.append("INVALID_PAYOUT_OR_COSTS")

    direction_u = (receipt.direction or "").strip().upper()
    result_u = (receipt.official_result or "").strip().upper()
    if direction_u not in {"CALL", "PUT"} or result_u not in {"WIN", "LOSS", "DRAW"}:
        reasons.append("OFFICIAL_RESULT_INCONSISTENT_WITH_PRICES")
    elif (
        math.isfinite(receipt.open_price)
        and math.isfinite(receipt.official_settlement_price)
        and receipt.open_price > 0.0
        and receipt.official_settlement_price > 0.0
    ):
        implied = _expected_result_from_prices(
            direction_u, receipt.open_price, receipt.official_settlement_price
        )
        if implied != result_u:
            reasons.append("OFFICIAL_RESULT_INCONSISTENT_WITH_PRICES")

    return reasons


def reconcile_signals_and_receipts(
    signals: Sequence[TitanSignalRecord],
    receipts: Sequence[OfficialBrokerReceipt],
    *,
    max_time_diff_ms: int = 5_000,
    max_price_rel_diff: float = 1e-3,
    min_reconciled_target: int = MIN_RECONCILED_RECEIPTS,
) -> dict[str, Any]:
    """Perform strict 1:1 auditable reconciliation between TITAN signals and broker receipts."""
    items: list[ReconciliationItem] = []
    anomaly_counts: dict[str, int] = {}

    def _record_anomaly(code: str) -> None:
        anomaly_counts[code] = anomaly_counts.get(code, 0) + 1

    # Detect duplicate signal_ids
    sig_by_id: dict[str, list[TitanSignalRecord]] = {}
    for sig in signals:
        sig_by_id.setdefault(sig.signal_id.strip(), []).append(sig)

    duplicate_signal_ids = {sid for sid, lst in sig_by_id.items() if not sid or len(lst) > 1}
    for sid in sorted(duplicate_signal_ids):
        for _ in sig_by_id[sid]:
            _record_anomaly("DUPLICATE_SIGNAL_ID")
            items.append(
                ReconciliationItem(
                    signal_id=sid or None,
                    broker_operation_id=None,
                    status="REJECTED",
                    reasons=("DUPLICATE_SIGNAL_ID",),
                )
            )

    # Detect duplicate broker_operation_id and duplicate signal_id across receipts
    op_id_counts: dict[str, int] = {}
    rcpt_by_signal: dict[str, list[OfficialBrokerReceipt]] = {}
    for r in receipts:
        op_id = (r.broker_operation_id or "").strip()
        if op_id:
            op_id_counts[op_id] = op_id_counts.get(op_id, 0) + 1
        rcpt_by_signal.setdefault((r.signal_id or "").strip(), []).append(r)

    duplicate_op_ids = {oid for oid, c in op_id_counts.items() if c > 1}
    matched_signal_ids: set[str] = set()
    reconciled_count = 0

    for r in receipts:
        reasons = list(evaluate_receipt_rejection_criteria(r))
        op_id = (r.broker_operation_id or "").strip()
        sid = (r.signal_id or "").strip()

        if op_id and op_id in duplicate_op_ids:
            reasons.append("DUPLICATE_BROKER_OPERATION_ID")
        if sid and len(rcpt_by_signal.get(sid, [])) > 1:
            reasons.append("DUPLICATE_RECEIPT_FOR_SIGNAL_ID")

        if not sid or sid not in sig_by_id:
            reasons.append("MISSING_SIGNAL_FOR_RECEIPT")
            for code in sorted(set(reasons)):
                _record_anomaly(code)
            items.append(
                ReconciliationItem(
                    signal_id=sid or None,
                    broker_operation_id=op_id or None,
                    status="REJECTED",
                    reasons=tuple(sorted(set(reasons))),
                )
            )
            continue

        if sid in duplicate_signal_ids:
            reasons.append("DUPLICATE_SIGNAL_ID")
            for code in sorted(set(reasons)):
                _record_anomaly(code)
            items.append(
                ReconciliationItem(
                    signal_id=sid,
                    broker_operation_id=op_id or None,
                    status="REJECTED",
                    reasons=tuple(sorted(set(reasons))),
                )
            )
            continue

        matched_signal_ids.add(sid)
        sig = sig_by_id[sid][0]

        # Correspondence checks (symbol, timeframe, direction)
        if (
            sig.symbol.strip().upper() != r.symbol.strip().upper()
            or sig.timeframe.strip().upper() != r.timeframe.strip().upper()
            or sig.predicted_direction.strip().upper() != r.direction.strip().upper()
        ):
            reasons.append("WRONG_SIGNAL_OPERATION_CORRESPONDENCE")

        # Temporal divergence checks
        entry_diff = abs(int(r.entry_timestamp_ms) - int(sig.entry_timestamp_ms))
        expiry_diff = abs(int(r.expiry_timestamp_ms) - int(sig.expected_expiry_ms))
        if entry_diff > max_time_diff_ms:
            reasons.append("TEMPORAL_DIVERGENCE_ENTRY")
        if expiry_diff > max_time_diff_ms:
            reasons.append("TEMPORAL_DIVERGENCE_EXPIRY")

        # Price consistency checks
        open_rel: float | None = None
        settle_rel: float | None = None
        if (
            math.isfinite(sig.local_entry_price)
            and sig.local_entry_price > 0.0
            and math.isfinite(r.open_price)
            and r.open_price > 0.0
        ):
            open_rel = abs(r.open_price - sig.local_entry_price) / sig.local_entry_price
            if open_rel > max_price_rel_diff:
                reasons.append("OPEN_PRICE_DIVERGENCE")
        else:
            reasons.append("INCONSISTENT_OR_NON_POSITIVE_PRICES")

        if (
            math.isfinite(sig.local_exit_price)
            and sig.local_exit_price > 0.0
            and math.isfinite(r.official_settlement_price)
            and r.official_settlement_price > 0.0
        ):
            settle_rel = (
                abs(r.official_settlement_price - sig.local_exit_price) / sig.local_exit_price
            )
            if settle_rel > max_price_rel_diff:
                reasons.append("SETTLEMENT_PRICE_DIVERGENCE")
        else:
            reasons.append("INCONSISTENT_OR_NON_POSITIVE_PRICES")

        # Result divergence check
        if sig.local_result.strip().upper() != r.official_result.strip().upper():
            reasons.append("RESULT_DIVERGENT_FROM_LOCAL")

        unique_reasons = tuple(sorted(set(reasons)))
        if unique_reasons:
            for code in unique_reasons:
                _record_anomaly(code)
            items.append(
                ReconciliationItem(
                    signal_id=sid,
                    broker_operation_id=op_id or None,
                    status="REJECTED",
                    reasons=unique_reasons,
                    entry_time_diff_ms=entry_diff,
                    expiry_time_diff_ms=expiry_diff,
                    open_price_rel_diff=round(open_rel, 8) if open_rel is not None else None,
                    settlement_price_rel_diff=round(settle_rel, 8) if settle_rel is not None else None,
                )
            )
        else:
            res_u = r.official_result.strip().upper()
            net_ret = (
                float(r.payout) - float(r.costs)
                if res_u == "WIN"
                else (-float(r.costs) if res_u == "DRAW" else -1.0 - float(r.costs))
            )
            reconciled_count += 1
            items.append(
                ReconciliationItem(
                    signal_id=sid,
                    broker_operation_id=op_id,
                    status="RECONCILED_1TO1",
                    reasons=(),
                    entry_time_diff_ms=entry_diff,
                    expiry_time_diff_ms=expiry_diff,
                    open_price_rel_diff=round(open_rel, 8) if open_rel is not None else None,
                    settlement_price_rel_diff=round(settle_rel, 8) if settle_rel is not None else None,
                    net_return=round(net_ret, 6),
                )
            )

    # Unmatched signals (missing receipt)
    for sid, lst in sig_by_id.items():
        if sid in duplicate_signal_ids or sid in matched_signal_ids:
            continue
        _record_anomaly("MISSING_RECEIPT_FOR_SIGNAL")
        items.append(
            ReconciliationItem(
                signal_id=sid,
                broker_operation_id=None,
                status="REJECTED",
                reasons=("MISSING_RECEIPT_FOR_SIGNAL",),
            )
        )

    total_anomalies = sum(anomaly_counts.values())
    gate_passed = reconciled_count >= int(min_reconciled_target) and total_anomalies == 0
    return {
        "n_signals": len(signals),
        "n_receipts": len(receipts),
        "reconciled_count": reconciled_count,
        "rejected_count": sum(1 for i in items if i.status != "RECONCILED_1TO1"),
        "min_reconciled_target": int(min_reconciled_target),
        "progress_label": f"{reconciled_count}/{int(min_reconciled_target)}",
        "anomaly_count": total_anomalies,
        "anomaly_counts": anomaly_counts,
        "one_to_one_strict": True,
        "readiness_gate_passed": gate_passed,
        "readiness_status": "READY_FOR_ECONOMIC_REVIEW" if gate_passed else "BLOCKED_AGUARDAR",
        "operational_decision": OPERATIONAL_DECISION,
        "items": [
            {
                "signal_id": it.signal_id,
                "broker_operation_id": it.broker_operation_id,
                "status": it.status,
                "reasons": list(it.reasons),
                "entry_time_diff_ms": it.entry_time_diff_ms,
                "expiry_time_diff_ms": it.expiry_time_diff_ms,
                "open_price_rel_diff": it.open_price_rel_diff,
                "settlement_price_rel_diff": it.settlement_price_rel_diff,
                "net_return": it.net_return,
            }
            for it in items
        ],
    }


# ---------------------------------------------------------------------------
# Pillar 3: Microstructure Infrastructure (Composing Front C Contracts)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DataProvenance:
    """Mandatory provenance metadata for legitimate microstructure data batches."""

    source_provider: str
    license_verified: bool
    data_origin: str
    sha256_manifest: str
    captured_at_ms: int


@dataclass(frozen=True)
class DepthLevel:
    """Single order-book price/size level."""

    price: float
    size: float


@dataclass(frozen=True)
class OrderBookSnapshot:
    """L2 order-book snapshot with origin/receive timestamps for latency auditing."""

    symbol: str
    origin_timestamp_ms: int
    receive_timestamp_ms: int
    bids: tuple[DepthLevel, ...]
    asks: tuple[DepthLevel, ...]
    market_type: str = "OTC"


@dataclass(frozen=True)
class ReferenceMarketQuote:
    """Synchronized conventional-vs-OTC reference quote for basis/divergence tracking."""

    otc_symbol: str
    conventional_symbol: str
    origin_timestamp_ms: int
    receive_timestamp_ms: int
    otc_mid: float
    conventional_mid: float
    conventional_source: str
    is_settlement_substitute: bool = False


@dataclass(frozen=True)
class MicrostructureBatch:
    """Complete offline microstructure batch extending Front C TickQuoteRecord."""

    provenance: DataProvenance
    ticks: tuple[TickQuoteRecord, ...]
    order_books: tuple[OrderBookSnapshot, ...] = ()
    reference_quotes: tuple[ReferenceMarketQuote, ...] = ()
    live_collection_enabled: bool = False

    def __post_init__(self) -> None:
        if self.live_collection_enabled:
            raise ValueError(
                "LIVE_COLLECTION_ENABLED must remain False in Front D microstructure infrastructure."
            )


def validate_microstructure_infrastructure_batch(
    batch: MicrostructureBatch,
    *,
    feed_contract: MicrostructureFeedContract | None = None,
    max_latency_ms: int = 2_000,
) -> dict[str, Any]:
    """Fail-closed validation of provenance, ticks (Front C), order-book depth, latency & OTC-vs-conv ref."""
    reasons: list[str] = []

    # 1. Provenance validation
    prov = batch.provenance
    if not prov.source_provider or not prov.source_provider.strip():
        reasons.append("PROVENANCE_PROVIDER_MISSING")
    if not prov.license_verified:
        reasons.append("PROVENANCE_LICENSE_NOT_VERIFIED")
    if (
        _is_forbidden_origin(prov.data_origin)
        or prov.data_origin.strip().upper() not in ALLOWED_PROVENANCE_ORIGINS
    ):
        reasons.append("PROVENANCE_SYNTHETIC_OR_UNAUTHORIZED_ORIGIN")
    if not _is_valid_sha256(prov.sha256_manifest):
        reasons.append("PROVENANCE_SHA256_INVALID")
    if not isinstance(prov.captured_at_ms, int) or prov.captured_at_ms <= 0:
        reasons.append("PROVENANCE_CAPTURE_TIMESTAMP_INVALID")

    # 2. Reuse Front C tick/bid-ask/spread validation (zero duplication)
    tick_report = validate_microstructure_feed(batch.ticks, contract=feed_contract)
    if not tick_report.get("valid", False):
        reasons.append("TICK_FEED_CONTRACT_FAILED")

    # 3. Order-book depth & latency validation
    invalid_books = 0
    book_latencies_ms: list[int] = []
    prev_book_ts: int | None = None
    for ob in batch.order_books:
        lat = int(ob.receive_timestamp_ms) - int(ob.origin_timestamp_ms)
        book_latencies_ms.append(lat)
        book_ok = True
        if not ob.symbol or lat < 0 or lat > max_latency_ms:
            book_ok = False
        if prev_book_ts is not None and ob.origin_timestamp_ms < prev_book_ts:
            book_ok = False
        prev_book_ts = ob.origin_timestamp_ms
        if not ob.bids or not ob.asks:
            book_ok = False
        else:
            # Bids strictly descending, asks strictly ascending, best_ask >= best_bid > 0
            for idx, lvl in enumerate(ob.bids):
                if (
                    not math.isfinite(lvl.price)
                    or not math.isfinite(lvl.size)
                    or lvl.price <= 0.0
                    or lvl.size <= 0.0
                ):
                    book_ok = False
                if idx > 0 and lvl.price >= ob.bids[idx - 1].price:
                    book_ok = False
            for idx, lvl in enumerate(ob.asks):
                if (
                    not math.isfinite(lvl.price)
                    or not math.isfinite(lvl.size)
                    or lvl.price <= 0.0
                    or lvl.size <= 0.0
                ):
                    book_ok = False
                if idx > 0 and lvl.price <= ob.asks[idx - 1].price:
                    book_ok = False
            if ob.asks[0].price < ob.bids[0].price:
                book_ok = False
        if not book_ok:
            invalid_books += 1
    if invalid_books > 0:
        reasons.append(f"ORDER_BOOK_INVALID:{invalid_books}")

    # 4. Conventional-vs-OTC reference quote validation
    invalid_refs = 0
    basis_bps_list: list[float] = []
    for ref in batch.reference_quotes:
        lat = int(ref.receive_timestamp_ms) - int(ref.origin_timestamp_ms)
        ref_ok = True
        if (
            not ref.otc_symbol
            or not ref.conventional_symbol
            or not ref.conventional_source
            or ref.is_settlement_substitute
            or lat < 0
            or lat > max_latency_ms
            or not math.isfinite(ref.otc_mid)
            or not math.isfinite(ref.conventional_mid)
            or ref.otc_mid <= 0.0
            or ref.conventional_mid <= 0.0
        ):
            ref_ok = False
        else:
            basis_bps = ((ref.otc_mid - ref.conventional_mid) / ref.conventional_mid) * 10_000.0
            basis_bps_list.append(basis_bps)
        if not ref_ok:
            invalid_refs += 1
    if invalid_refs > 0:
        reasons.append(f"REFERENCE_MARKET_QUOTE_INVALID:{invalid_refs}")

    valid = len(reasons) == 0
    return {
        "valid": valid,
        "status": "VALID_OFFLINE_MICROSTRUCTURE_BATCH" if valid else "REJECTED_FAIL_CLOSED",
        "reasons": reasons,
        "live_collection_enabled": LIVE_COLLECTION_ENABLED,
        "synthetic_data_policy": SYNTHETIC_DATA,
        "tick_validation": tick_report,
        "order_book_count": len(batch.order_books),
        "invalid_order_books": invalid_books,
        "order_book_max_latency_ms": max(book_latencies_ms) if book_latencies_ms else None,
        "reference_quote_count": len(batch.reference_quotes),
        "invalid_reference_quotes": invalid_refs,
        "mean_otc_vs_conventional_basis_bps": (
            round(float(np.mean(basis_bps_list)), 4) if basis_bps_list else None
        ),
    }


# ---------------------------------------------------------------------------
# Pillar 4: Isolated Neon Staging Verification Harness (Strictly Offline)
# ---------------------------------------------------------------------------


class _InMemoryCursor:
    def __init__(self, rows: list[tuple[Any, ...]]):
        self._rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class _InMemoryStagingPostgres:
    """Deterministic in-memory transactional Postgres simulator for offline Neon staging tests.

    Never opens any network socket, never imports psycopg, never touches real Neon.
    """

    def __init__(self) -> None:
        self._state_lock = threading.Lock()
        self._advisory_lock = threading.Lock()
        self.schema_created_count: int = 0
        self.advisory_lock_acquisitions: int = 0
        self.next_id: int = 1
        self.committed_rows: list[tuple[int, bytes, str, int, str]] = []
        self.fail_next_commit: bool = False
        self.unreachable: bool = False

    def connect(self, dsn: str, connect_timeout: int = 10) -> "_InMemoryStagingConn":
        if self.unreachable:
            raise ConnectionError(f"simulated unreachable staging host for {dsn}")
        return _InMemoryStagingConn(self)


class _InMemoryStagingConn:
    def __init__(self, db: _InMemoryStagingPostgres) -> None:
        self._db = db
        self._staged_rows: list[tuple[int, bytes, str, int, str]] | None = None
        self._holds_advisory: bool = False

    def __enter__(self) -> "_InMemoryStagingConn":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self._staged_rows = None
        if self._holds_advisory:
            self._holds_advisory = False
            self._db._advisory_lock.release()
        return False

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> _InMemoryCursor:
        sql_norm = " ".join(sql.strip().split()).upper()
        if sql_norm.startswith("CREATE TABLE"):
            with self._db._state_lock:
                self._db.schema_created_count += 1
            return _InMemoryCursor([])

        if "PG_ADVISORY_XACT_LOCK" in sql_norm:
            self._db._advisory_lock.acquire()
            self._holds_advisory = True
            with self._db._state_lock:
                self._db.advisory_lock_acquisitions += 1
            return _InMemoryCursor([(1,)])

        if sql_norm.startswith("INSERT INTO TITAN_SQLITE_SNAPSHOTS"):
            assert params is not None
            with self._db._state_lock:
                if self._staged_rows is None:
                    self._staged_rows = list(self._db.committed_rows)
                row_id = self._db.next_id
                self._db.next_id += 1
                self._staged_rows.append(
                    (row_id, bytes(params[0]), str(params[1]), int(params[2]), str(params[3]))
                )
            return _InMemoryCursor([])

        if sql_norm.startswith("DELETE FROM TITAN_SQLITE_SNAPSHOTS"):
            assert params is not None
            keep = max(1, int(params[0]))
            if self._staged_rows is None:
                with self._db._state_lock:
                    self._staged_rows = list(self._db.committed_rows)
            self._staged_rows.sort(key=lambda r: r[0], reverse=True)
            self._staged_rows = self._staged_rows[:keep]
            self._staged_rows.sort(key=lambda r: r[0])
            return _InMemoryCursor([])

        if sql_norm.startswith("SELECT PAYLOAD, SHA256, UNCOMPRESSED_BYTES"):
            with self._db._state_lock:
                rows = sorted(self._db.committed_rows, key=lambda r: r[0], reverse=True)[:3]
            return _InMemoryCursor([(r[1], r[2], r[3]) for r in rows])

        raise NotImplementedError(f"Unsupported SQL in offline staging simulator: {sql}")

    def commit(self) -> None:
        if self._db.fail_next_commit:
            self._db.fail_next_commit = False
            self._staged_rows = None
            raise RuntimeError("simulated transactional commit failure")
        if self._staged_rows is not None:
            with self._db._state_lock:
                self._db.committed_rows = list(self._staged_rows)
            self._staged_rows = None


def _canonical_sqlite_records_sha256(db_path: Path) -> str:
    """Compute canonical SHA-256 over candles, decisions, and audit rows in a SQLite DB."""
    h = hashlib.sha256()
    with sqlite3.connect(db_path) as conn:
        for table, order_col in (
            ("candles", "symbol, interval, open_time_ms"),
            ("decisions", "id"),
            ("audit_events", "id"),
        ):
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if not exists:
                continue
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY {order_col}").fetchall()
            h.update(f"TABLE:{table}\n".encode("utf-8"))
            for row in rows:
                h.update(json.dumps(list(row), sort_keys=True, default=str).encode("utf-8"))
                h.update(b"\n")
    return h.hexdigest()


def run_offline_neon_staging_harness(work_dir: Path | None = None) -> dict[str, Any]:
    """Verify all 7 Neon staging persistence properties strictly offline (zero real Neon)."""
    staging_dsn = "postgresql://staging_user:super_secret_token@staging-offline.local/titan_staging"
    redacted_check = redact_credentials(f"error connecting to {staging_dsn}")
    credentials_redacted = "super_secret_token" not in redacted_check

    def _run_in_dir(base: Path) -> dict[str, Any]:
        pg = _InMemoryStagingPostgres()
        db_path = base / "titan_staging.sqlite3"
        store = Store(db_path)
        checks: dict[str, dict[str, Any]] = {}

        try:
            # 1. Read/Write persistence
            base_ms = 1_797_100_000_000
            for i in range(5):
                store.insert_candle(
                    Candle(
                        symbol="BTCUSDT.OTC",
                        interval="1m",
                        open_time_ms=base_ms + i * 60_000,
                        received_at_ms=base_ms + (i + 1) * 60_000,
                        open=100.0 + i,
                        high=101.0 + i,
                        low=99.5 + i,
                        close=100.5 + i,
                        volume=10.0 + i,
                        source="REST_HISTORICAL",
                    )
                )
            dec_id = store.add_decision(
                {
                    "decided_at_ms": base_ms + 300_000,
                    "symbol": "BTCUSDT.OTC",
                    "interval": "1m",
                    "horizon": "5m",
                    "signal": "AGUARDAR",
                    "p_up": 0.50,
                    "p_down": 0.50,
                    "confidence": 0.0,
                    "consensus": "OFFLINE_STAGING",
                    "regime": "NEUTRAL",
                    "data_quality": "OK",
                    "justification": "FRONT_D_OFFLINE_STAGING_CHECK",
                    "model_version": "front_d_offline",
                    "provenance": "REST_HISTORICAL",
                    "close_at_decision": 104.5,
                }
            )
            candles_read = store.recent_candles("BTCUSDT.OTC", "1m", 10)
            decisions_read = store.recent_decisions(limit=10)
            checks["read_write_persistence"] = {
                "passed": len(candles_read) == 5 and len(decisions_read) >= 1 and dec_id > 0,
                "candles_written": 5,
                "candles_read": len(candles_read),
                "decisions_read": len(decisions_read),
            }

            # 2. Transactional integrity (failed commit rolls back and never confirms)
            tx_metrics = SnapshotMetrics()
            pg.fail_next_commit = True
            tx_ok = save_snapshot_guarded(
                store,
                database_url=staging_dsn,
                connector=pg.connect,
                metrics=tx_metrics,
                max_retries=1,
                sleep_fn=lambda _: None,
            )
            checks["transactional_integrity"] = {
                "passed": (not tx_ok)
                and len(pg.committed_rows) == 0
                and tx_metrics.successes == 0
                and tx_metrics.failures == 1,
                "failed_commit_returned_false": not tx_ok,
                "committed_rows_after_rollback": len(pg.committed_rows),
            }

            # Commit a valid snapshot for subsequent checks
            pre_snapshot_sha = _canonical_sqlite_records_sha256(db_path)
            saved_ok = save_snapshot_guarded(
                store,
                database_url=staging_dsn,
                connector=pg.connect,
                keep=3,
                max_retries=1,
                sleep_fn=lambda _: None,
            )

            # 3. Idempotency (repeated DDL & repeated bootstrap_restore on healthy DB)
            with pg.connect(staging_dsn) as conn:
                ensure_snapshot_schema(conn)
                ensure_snapshot_schema(conn)
            lifecycle = NeonPersistenceLifecycle(
                config=NeonPersistenceConfig(database_url=staging_dsn, max_retries=1),
                connector=pg.connect,
                sleep_fn=lambda _: None,
            )
            st1 = lifecycle.bootstrap_restore(db_path)
            st2 = lifecycle.bootstrap_restore(db_path)
            checks["idempotency"] = {
                "passed": saved_ok
                and st1["startup_status"] == "local_healthy_preserved"
                and st2["startup_status"] == "local_healthy_preserved"
                and st1["restored_from_neon"] is False
                and st2["restored_from_neon"] is False,
                "first_status": st1["startup_status"],
                "second_status": st2["startup_status"],
                "schema_ddl_invocations": pg.schema_created_count,
            }

            # 4. Failure recovery: (a) unreachable host degrades gracefully; (b) corrupt local restored
            pg.unreachable = True
            missing_path = base / "missing_while_unreachable.sqlite3"
            unreachable_lc = NeonPersistenceLifecycle(
                config=NeonPersistenceConfig(database_url=staging_dsn, max_retries=1),
                connector=pg.connect,
                sleep_fn=lambda _: None,
            )
            unreach_st = unreachable_lc.bootstrap_restore(missing_path)
            pg.unreachable = False

            corrupt_path = base / "corrupt_local.sqlite3"
            corrupt_path.write_bytes(b"NOT_A_VALID_SQLITE_DATABASE_HEADER_CORRUPT")
            restored_ok = restore_sqlite_guarded(
                corrupt_path,
                database_url=staging_dsn,
                connector=pg.connect,
                max_retries=1,
                sleep_fn=lambda _: None,
            )
            preserved_backups = list(base.glob("corrupt_local.sqlite3.corrupt-*"))
            checks["failure_recovery"] = {
                "passed": (unreach_st["restored_from_neon"] is False)
                and (unreach_st["last_startup_error_type"] == "ConnectionError")
                and restored_ok
                and sqlite_integrity_ok(corrupt_path)
                and len(preserved_backups) == 1,
                "unreachable_fallback_error": unreach_st["last_startup_error_type"],
                "corrupt_restored": restored_ok,
                "corrupt_preserved_backups": len(preserved_backups),
            }

            # 5. Concurrency (4 parallel workers serialized via pg_advisory_xact_lock)
            locks_before = pg.advisory_lock_acquisitions

            def _worker(_: int) -> bool:
                return save_snapshot_guarded(
                    store,
                    database_url=staging_dsn,
                    connector=pg.connect,
                    keep=3,
                    max_retries=1,
                    sleep_fn=lambda _: None,
                )

            with ThreadPoolExecutor(max_workers=4) as pool:
                worker_results = list(pool.map(_worker, range(4)))
            locks_acquired = pg.advisory_lock_acquisitions - locks_before
            checks["concurrency"] = {
                "passed": all(worker_results)
                and locks_acquired == 4
                and len(pg.committed_rows) == 3,
                "workers_succeeded": sum(1 for r in worker_results if r),
                "advisory_locks_acquired": locks_acquired,
                "retained_snapshots_keep_3": len(pg.committed_rows),
            }

            # 6. Audit persistence (audit records survive snapshot + restore)
            store.archive_and_open_session(base_ms + 900_000)
            audit_before = store.recent_audit(limit=30)
            save_snapshot_guarded(
                store,
                database_url=staging_dsn,
                connector=pg.connect,
                keep=3,
                max_retries=1,
                sleep_fn=lambda _: None,
            )
            audit_restore_path = base / "restored_for_audit.sqlite3"
            restore_sqlite_guarded(
                audit_restore_path,
                database_url=staging_dsn,
                connector=pg.connect,
                max_retries=1,
                sleep_fn=lambda _: None,
            )
            restored_store = Store(audit_restore_path)
            try:
                audit_after = restored_store.recent_audit(limit=30)
            finally:
                restored_store.close()
            checks["audit_persistence"] = {
                "passed": len(audit_before) >= 1 and len(audit_after) == len(audit_before),
                "audit_rows_before": len(audit_before),
                "audit_rows_after": len(audit_after),
            }

            # 7. Historical record SHA-256 integrity (before snapshot == after restore)
            sha_before_final = _canonical_sqlite_records_sha256(db_path)
            sha_after_final = _canonical_sqlite_records_sha256(audit_restore_path)
            checks["historical_record_sha256_integrity"] = {
                "passed": sha_before_final == sha_after_final and pre_snapshot_sha != "",
                "sha256_before": sha_before_final,
                "sha256_after": sha_after_final,
            }
        finally:
            store.close()

        all_passed = all(c["passed"] for c in checks.values()) and credentials_redacted
        return {
            "harness_mode": "OFFLINE_IN_MEMORY_STAGING_SIMULATION",
            "live_neon_connected": False,
            "psycopg_installed_by_harness": False,
            "staging_validated": False,
            "requires_human_authorization_for_real_staging": True,
            "credentials_redacted": credentials_redacted,
            "properties_passed": sum(1 for c in checks.values() if c["passed"]),
            "properties_total": len(checks),
            "all_offline_checks_passed": all_passed,
            "checks": checks,
            "operational_decision": OPERATIONAL_DECISION,
        }

    if work_dir is not None:
        work_dir.mkdir(parents=True, exist_ok=True)
        return _run_in_dir(work_dir)
    with tempfile.TemporaryDirectory(prefix="titan-front-d-neon-staging-") as tmp:
        return _run_in_dir(Path(tmp))


# ---------------------------------------------------------------------------
# Pillar 5: Prospective Validation Immutable Hash-Chained Ledger
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProspectiveLedgerEntry:
    """Single immutable record in the prospective validation SHA-256 hash chain."""

    seq: int
    entry_type: str
    timestamp_ms: int
    symbol: str
    timeframe: str
    payload: dict[str, Any]
    prev_hash: str
    entry_hash: str


def _compute_ledger_entry_hash(
    *,
    seq: int,
    entry_type: str,
    timestamp_ms: int,
    symbol: str,
    timeframe: str,
    payload: Mapping[str, Any],
    prev_hash: str,
) -> str:
    canonical = json.dumps(
        {
            "seq": seq,
            "entry_type": entry_type,
            "timestamp_ms": timestamp_ms,
            "symbol": symbol,
            "timeframe": timeframe,
            "payload": payload,
            "prev_hash": prev_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ProspectiveValidationLedger:
    """Append-only SHA-256 hash-chained ledger for strictly future prospective evaluation."""

    def __init__(self, *, dev_cutoff_ms: int = DEV_CUTOFF_MS) -> None:
        self.dev_cutoff_ms: int = int(dev_cutoff_ms)
        self._entries: list[ProspectiveLedgerEntry] = []
        self._seen_prediction_ids: set[str] = set()
        self._seen_outcome_signal_ids: set[str] = set()
        self._seen_broker_op_ids: set[str] = set()

    @property
    def entries(self) -> tuple[ProspectiveLedgerEntry, ...]:
        return tuple(self._entries)

    def _validate_common(
        self,
        *,
        timestamp_ms: int,
        symbol: str,
        timeframe: str,
        is_synthetic: bool = False,
    ) -> str:
        if is_synthetic:
            raise ValueError("SYNTHETIC_DATA=PROHIBITED: synthetic entries are forbidden.")
        if not isinstance(timestamp_ms, int) or timestamp_ms <= self.dev_cutoff_ms:
            raise ValueError(
                f"Prospective timestamp_ms ({timestamp_ms}) must be strictly > DEV_CUTOFF_MS "
                f"({self.dev_cutoff_ms}) to preserve frozen holdout and dev separation."
            )
        if self._entries and timestamp_ms < self._entries[-1].timestamp_ms:
            raise ValueError("Prospective ledger requires monotonically non-decreasing timestamps.")
        tf = timeframe.strip().upper()
        if tf not in SUPPORTED_TIMEFRAMES:
            raise ValueError(f"Unsupported timeframe {timeframe!r}; expected {SUPPORTED_TIMEFRAMES}.")
        if not symbol or not symbol.strip():
            raise ValueError("symbol must be non-empty.")
        return tf

    def _append(
        self,
        *,
        entry_type: str,
        timestamp_ms: int,
        symbol: str,
        timeframe: str,
        payload: dict[str, Any],
    ) -> ProspectiveLedgerEntry:
        seq = len(self._entries)
        prev_hash = self._entries[-1].entry_hash if self._entries else GENESIS_HASH
        entry_hash = _compute_ledger_entry_hash(
            seq=seq,
            entry_type=entry_type,
            timestamp_ms=timestamp_ms,
            symbol=symbol,
            timeframe=timeframe,
            payload=payload,
            prev_hash=prev_hash,
        )
        entry = ProspectiveLedgerEntry(
            seq=seq,
            entry_type=entry_type,
            timestamp_ms=timestamp_ms,
            symbol=symbol,
            timeframe=timeframe,
            payload=dict(payload),
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
        self._entries.append(entry)
        return entry

    def append_prediction(
        self,
        *,
        signal_id: str,
        timestamp_ms: int,
        symbol: str,
        timeframe: str,
        direction: str,
        calibrated_prob: float,
        prob_lcb_95: float,
        regime: str,
        is_synthetic: bool = False,
    ) -> ProspectiveLedgerEntry:
        tf = self._validate_common(
            timestamp_ms=timestamp_ms, symbol=symbol, timeframe=timeframe, is_synthetic=is_synthetic
        )
        sid = signal_id.strip()
        if not sid or sid in self._seen_prediction_ids:
            raise ValueError(f"Invalid or duplicate signal_id: {signal_id!r}")
        if direction.strip().upper() not in {"CALL", "PUT"}:
            raise ValueError(f"Invalid direction: {direction!r}")
        if not (0.0 <= calibrated_prob <= 1.0 and 0.0 <= prob_lcb_95 <= 1.0):
            raise ValueError("Probabilities must lie in [0, 1].")
        self._seen_prediction_ids.add(sid)
        return self._append(
            entry_type="PREDICTION",
            timestamp_ms=timestamp_ms,
            symbol=symbol.strip().upper(),
            timeframe=tf,
            payload={
                "signal_id": sid,
                "direction": direction.strip().upper(),
                "calibrated_prob": round(float(calibrated_prob), 6),
                "prob_lcb_95": round(float(prob_lcb_95), 6),
                "regime": str(regime),
            },
        )

    def append_abstention(
        self,
        *,
        timestamp_ms: int,
        symbol: str,
        timeframe: str,
        reason: str,
        regime: str,
        prob_lcb_95: float | None = None,
        is_synthetic: bool = False,
    ) -> ProspectiveLedgerEntry:
        tf = self._validate_common(
            timestamp_ms=timestamp_ms, symbol=symbol, timeframe=timeframe, is_synthetic=is_synthetic
        )
        return self._append(
            entry_type="ABSTENTION",
            timestamp_ms=timestamp_ms,
            symbol=symbol.strip().upper(),
            timeframe=tf,
            payload={
                "decision": DECISION_ABSTAIN,
                "reason": str(reason),
                "regime": str(regime),
                "prob_lcb_95": round(float(prob_lcb_95), 6) if prob_lcb_95 is not None else None,
            },
        )

    def append_official_outcome(
        self,
        *,
        signal_id: str,
        broker_operation_id: str,
        timestamp_ms: int,
        symbol: str,
        timeframe: str,
        official_result: str,
        payout: float,
        costs: float = 0.0,
        origin: str = "OFFICIAL_BROKER_EXPORT",
        is_synthetic: bool = False,
    ) -> ProspectiveLedgerEntry:
        tf = self._validate_common(
            timestamp_ms=timestamp_ms, symbol=symbol, timeframe=timeframe, is_synthetic=is_synthetic
        )
        sid = signal_id.strip()
        op_id = broker_operation_id.strip()
        if not sid or sid not in self._seen_prediction_ids:
            raise ValueError(f"Official outcome must reference an existing PREDICTION signal_id: {sid!r}")
        if sid in self._seen_outcome_signal_ids:
            raise ValueError(f"Duplicate official outcome for signal_id: {sid!r}")
        if not op_id or op_id in self._seen_broker_op_ids:
            raise ValueError(f"Missing or duplicate broker_operation_id: {op_id!r}")
        if _is_forbidden_origin(origin) or origin.strip().upper() not in ALLOWED_OFFICIAL_ORIGINS:
            raise ValueError(f"Forbidden or unverified outcome origin: {origin!r}")
        res_u = official_result.strip().upper()
        if res_u not in {"WIN", "LOSS", "DRAW"}:
            raise ValueError(f"Invalid official_result: {official_result!r}")
        if not math.isfinite(payout) or payout <= 0.0 or not math.isfinite(costs) or costs < 0.0:
            raise ValueError("Invalid payout or costs.")
        self._seen_outcome_signal_ids.add(sid)
        self._seen_broker_op_ids.add(op_id)
        return self._append(
            entry_type="OFFICIAL_OUTCOME",
            timestamp_ms=timestamp_ms,
            symbol=symbol.strip().upper(),
            timeframe=tf,
            payload={
                "signal_id": sid,
                "broker_operation_id": op_id,
                "official_result": res_u,
                "payout": round(float(payout), 6),
                "costs": round(float(costs), 6),
                "origin": origin.strip().upper(),
            },
        )

    def verify_chain_integrity(self) -> dict[str, Any]:
        """Verify every SHA-256 link, sequence number, and chronological invariant."""
        expected_prev = GENESIS_HASH
        prev_ts: int | None = None
        for idx, entry in enumerate(self._entries):
            if entry.seq != idx:
                return {"valid": False, "failed_seq": idx, "reason": "SEQUENCE_MISMATCH"}
            if entry.timestamp_ms <= self.dev_cutoff_ms:
                return {"valid": False, "failed_seq": idx, "reason": "HOLDOUT_OR_DEV_CUTOFF_VIOLATION"}
            if prev_ts is not None and entry.timestamp_ms < prev_ts:
                return {"valid": False, "failed_seq": idx, "reason": "NON_MONOTONIC_TIMESTAMP"}
            if entry.prev_hash != expected_prev:
                return {"valid": False, "failed_seq": idx, "reason": "PREV_HASH_MISMATCH"}
            recomputed = _compute_ledger_entry_hash(
                seq=entry.seq,
                entry_type=entry.entry_type,
                timestamp_ms=entry.timestamp_ms,
                symbol=entry.symbol,
                timeframe=entry.timeframe,
                payload=entry.payload,
                prev_hash=entry.prev_hash,
            )
            if recomputed != entry.entry_hash:
                return {"valid": False, "failed_seq": idx, "reason": "ENTRY_HASH_TAMPERED"}
            expected_prev = entry.entry_hash
            prev_ts = entry.timestamp_ms
        return {
            "valid": True,
            "entry_count": len(self._entries),
            "head_hash": expected_prev,
        }


def evaluate_prospective_readiness(
    ledger: ProspectiveValidationLedger,
    *,
    payout: float = DEFAULT_PAYOUT,
    min_samples_per_tf: int = MIN_RECONCILED_RECEIPTS,
    alpha: float = 0.05,
    embargo_bars: int = 5,
) -> dict[str, Any]:
    """Evaluate M1/M5/M15 prospective readiness with chronological splits, MBB 95% CI, BH/FDR & Bonferroni."""
    chain = ledger.verify_chain_integrity()
    if not chain["valid"]:
        return {
            "status": "BLOCKED_TAMPERED_LEDGER",
            "chain_integrity": chain,
            "operational_decision": OPERATIONAL_DECISION,
            "timeframes": {},
        }

    # Index entries by timeframe
    per_tf_preds: dict[str, int] = {tf: 0 for tf in SUPPORTED_TIMEFRAMES}
    per_tf_abst: dict[str, int] = {tf: 0 for tf in SUPPORTED_TIMEFRAMES}
    per_tf_outcomes: dict[str, list[dict[str, Any]]] = {tf: [] for tf in SUPPORTED_TIMEFRAMES}

    for entry in ledger.entries:
        if entry.entry_type == "PREDICTION":
            per_tf_preds[entry.timeframe] += 1
        elif entry.entry_type == "ABSTENTION":
            per_tf_abst[entry.timeframe] += 1
        elif entry.entry_type == "OFFICIAL_OUTCOME":
            per_tf_outcomes[entry.timeframe].append(entry.payload)

    tf_results: dict[str, dict[str, Any]] = {}
    p_values: list[float] = []
    tf_order = list(SUPPORTED_TIMEFRAMES)

    for tf in tf_order:
        outcomes = per_tf_outcomes[tf]
        n_settled = len(outcomes)
        n_preds = per_tf_preds[tf]
        n_abst = per_tf_abst[tf]
        total_decisions = n_preds + n_abst
        coverage = (n_preds / total_decisions) if total_decisions > 0 else 0.0

        # Chronological 60/20/20 split with embargo check
        n_train = int(n_settled * 0.60)
        n_cal = int(n_settled * 0.20)
        n_test = max(0, n_settled - n_train - n_cal)
        purged_wf_ready = n_settled >= max(min_samples_per_tf, 4 * (embargo_bars + 5))

        if n_settled == 0:
            stats = moving_block_bootstrap_ev_lcb(np.array([], dtype=float), payout=payout)
            mean_net_ev = None
        else:
            hits = np.array(
                [1.0 if o["official_result"] == "WIN" else 0.0 for o in outcomes], dtype=float
            )
            stats = moving_block_bootstrap_ev_lcb(hits, payout=payout, alpha=alpha)
            net_returns = [
                (float(o["payout"]) - float(o["costs"]))
                if o["official_result"] == "WIN"
                else (-float(o["costs"]) if o["official_result"] == "DRAW" else -1.0 - float(o["costs"]))
                for o in outcomes
            ]
            mean_net_ev = round(float(np.mean(net_returns)), 6)

        p_values.append(float(stats["p_value"]))
        tf_results[tf] = {
            "n_predictions": n_preds,
            "n_abstentions": n_abst,
            "n_official_outcomes": n_settled,
            "coverage_rate": round(coverage, 6),
            "chronological_split": {
                "train_n": n_train,
                "calibration_n": n_cal,
                "test_n": n_test,
                "embargo_bars": embargo_bars,
                "purged_wf_ready": purged_wf_ready,
            },
            "mean_net_ev_with_costs": mean_net_ev,
            "mbb_stats": stats,
            "meets_min_samples": n_settled >= int(min_samples_per_tf),
        }

    mtc = apply_multiple_testing_corrections(p_values, alpha=alpha)
    bh_survivors = 0
    bonf_survivors = 0
    for tf, corr in zip(tf_order, mtc):
        r = tf_results[tf]
        ev_lcb = r["mbb_stats"].get("ev_lcb")
        bh_pass = bool(corr["bh_significant"]) and r["meets_min_samples"] and ev_lcb is not None and ev_lcb > 0.0
        bonf_pass = bool(corr["bonferroni_significant"]) and r["meets_min_samples"] and ev_lcb is not None and ev_lcb > 0.0
        r["multiple_testing"] = corr
        r["economically_validated"] = bh_pass and bonf_pass
        if bh_pass:
            bh_survivors += 1
        if bonf_pass:
            bonf_survivors += 1

    any_validated = any(r["economically_validated"] for r in tf_results.values())
    return {
        "status": "PROSPECTIVE_CANDIDATE_FOUND" if any_validated else "BLOCKED_AGUARDAR",
        "holdout_status": HOLDOUT,
        "dev_cutoff_ms": ledger.dev_cutoff_ms,
        "payout_reference": payout,
        "breakeven_win_rate": round(1.0 / (1.0 + payout), 6),
        "chain_integrity": chain,
        "bh_fdr_survivors": bh_survivors,
        "bonferroni_survivors": bonf_survivors,
        "timeframes": tf_results,
        "operational_decision": OPERATIONAL_DECISION,
    }


# ---------------------------------------------------------------------------
# Full Front D Offline Infrastructure Audit Runner
# ---------------------------------------------------------------------------


def run_front_d_infrastructure_audit() -> dict[str, Any]:
    """Execute full offline Front D infrastructure audit across all 5 pillars."""
    xglobal_matrix = build_xglobal_technical_matrix()
    complementary_request = build_complementary_technical_request_pt_en()
    reconciliation_baseline = reconcile_signals_and_receipts(signals=[], receipts=[])
    neon_staging = run_offline_neon_staging_harness()
    empty_ledger = ProspectiveValidationLedger()
    prospective_baseline = evaluate_prospective_readiness(empty_ledger)
    minimal_baseline = verify_minimal_frozen_baseline_profile()

    return {
        "front": "FRONT_D_EVIDENCE_AND_PROSPECTIVE_INFRASTRUCTURE",
        "mode": FRONT_D_MODE,
        "generated_at_ms": int(time.time() * 1000),
        "guardrails": {
            "REAL_ORDERS": REAL_ORDERS,
            "LIVE_EXECUTION": LIVE_EXECUTION,
            "HOLDOUT": HOLDOUT,
            "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
            "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
            "SYNTHETIC_DATA": SYNTHETIC_DATA,
            "MARTINGALE": MARTINGALE,
            "OPERATIONAL_DECISION": OPERATIONAL_DECISION,
            "FRONT_B_DECISION": FRONT_B_DECISION,
        },
        "minimal_frozen_baseline": minimal_baseline,
        "xglobal_matrix": xglobal_matrix,
        "complementary_request_summary": {
            "auto_send_enabled": complementary_request["auto_send_enabled"],
            "requires_human_dispatch": complementary_request["requires_human_dispatch"],
            "invented_endpoints_count": complementary_request["invented_endpoints_count"],
            "requirements_covered": complementary_request["requirements_covered"],
        },
        "reconciliation_baseline": reconciliation_baseline,
        "neon_staging_offline_harness": neon_staging,
        "prospective_validation_baseline": prospective_baseline,
        "remaining_blockers": [
            "XGlobal: 0/8 documentos técnicos oficiais recebidos (dependência externa).",
            "Reconciliação 1:1: 0/30 recibos oficiais com broker_operation_id conciliados (dependência externa).",
            "Microestrutura: ausência de feed legítimo de bid/ask, spread, ticks sub-segundo, profundidade e referência convencional vs OTC.",
            "Neon Staging: validação real em banco staging isolado com psycopg[binary] pendente de autorização humana explícita.",
            "Validação Prospectiva: 0 operações futuras pós-DEV_CUTOFF_MS liquidadas oficialmente para avaliação M1/M5/M15.",
            "Vantagem Econômica: nenhum motor/timeframe possui EV_LCB_95 > 0 acima do breakeven de 55,56% (payout 80%).",
        ],
        "operational_decision": OPERATIONAL_DECISION,
    }
