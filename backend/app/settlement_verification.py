"""Ciclos 81-84: Fonte de Verdade, Interface Abstrata XGlobal, Importacao de Comprovantes e Reconciliacao.

Regras inegociaveis:
- REAL_ORDERS = 0
- LIVE_EXECUTION = "DISABLED"
- LIVE_BROKER_CONNECTION_ENABLED = False
- Nenhum resultado calculado internamente pode ser apresentado como liquidacao oficial.
- Dados ausentes nunca sao transformados em valores presumidos.
- Reconciliacao e estritamente nao-destrutiva (nunca altera registros originais).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from typing import Any, Callable, Mapping, Sequence

LIVE_BROKER_CONNECTION_ENABLED: bool = False
REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"

PROVENANCE_STATES: tuple[str, ...] = (
    "BROKER_VERIFIED",
    "FEED_DERIVED",
    "THEORETICAL_ONLY",
    "BROKER_RECEIPT_MISSING",
    "UNVERIFIABLE",
    "CONFLICTING_EVIDENCE",
)

EVIDENCE_LAYERS: tuple[str, ...] = (
    "feed_observed_price",
    "closed_candle_price",
    "theoretical_entry_price",
    "theoretical_expiry_price",
    "titan_calculated_outcome",
    "official_broker_outcome",
    "unverifiable_outcome",
)

VALID_DIRECTIONS: frozenset[str] = frozenset({"COMPRA", "VENDA", "CALL", "PUT", "UP", "DOWN"})
VALID_OUTCOMES: frozenset[str] = frozenset({"WIN", "LOSS", "TIE", "DRAW"})

# Auditoria objetiva (Ciclo 81) de como o TITAN registra os 11 campos atualmente.
TITAN_RECORDING_AUDIT: dict[str, dict[str, Any]] = {
    "symbol": {
        "recorded": True,
        "modules": ["service.py", "filter_monitor.py", "prospective_observation.py", "settlement_sync_audit.py"],
        "provenance": "FEED_DERIVED",
        "notes": "Par XGlobal OTC (ex.: EURUSD.OTC) capturado do feed publico.",
    },
    "decision_time": {
        "recorded": True,
        "modules": ["filter_monitor.py", "prospective_observation.py", "settlement_sync_audit.py"],
        "provenance": "FEED_DERIVED",
        "notes": "Timestamp local decided_at_ms do servidor TITAN no momento da decisao.",
    },
    "entry_price": {
        "recorded": True,
        "modules": ["filter_monitor.py", "prospective_observation.py", "settlement_sync_audit.py"],
        "provenance": "THEORETICAL_ONLY",
        "notes": "entry_close derivado do candle fechado/feed; nao e preco oficial de execucao da corretora.",
    },
    "expiry_price": {
        "recorded": True,
        "modules": ["filter_monitor.py", "prospective_observation.py", "settlement_sync_audit.py"],
        "provenance": "THEORETICAL_ONLY",
        "notes": "exit_close derivado do candle de expiracao no feed; nao e preco contratual de liquidacao.",
    },
    "direction": {
        "recorded": True,
        "modules": ["service.py", "filter_monitor.py", "prospective_observation.py"],
        "provenance": "THEORETICAL_ONLY",
        "notes": "COMPRA/VENDA ou AGUARDAR produzido pelo pipeline interno.",
    },
    "timeframe": {
        "recorded": True,
        "modules": ["service.py", "filter_monitor.py", "prospective_observation.py"],
        "provenance": "FEED_DERIVED",
        "notes": "1m, 5m ou 15m conforme agregacao do feed publico.",
    },
    "payout": {
        "recorded": False,
        "modules": ["filter_monitor.py", "probabilistic_forecast.py"],
        "provenance": "THEORETICAL_ONLY",
        "notes": "Payout fixo hipotetico (0.80) assumido em hypothetical_pnl; payout efetivo da corretora nao e capturado.",
    },
    "outcome": {
        "recorded": True,
        "modules": ["filter_monitor.py", "prospective_observation.py"],
        "provenance": "THEORETICAL_ONLY",
        "notes": "WIN/LOSS/TIE calculado internamente comparando entry_close e exit_close do feed.",
    },
    "price_source": {
        "recorded": True,
        "modules": ["xglobal.py", "market_data_infra.py", "settlement_sync_audit.py"],
        "provenance": "FEED_DERIVED",
        "notes": "Agregador publico REST (/candles, /symbols) e WebSocket (symbol.price.update) da XGlobal.",
    },
    "operation_id": {
        "recorded": False,
        "modules": ["filter_monitor.py"],
        "provenance": "BROKER_RECEIPT_MISSING",
        "notes": "trade_id permanece null nas observacoes; existe apenas id interno local do banco.",
    },
    "settlement_evidence": {
        "recorded": False,
        "modules": ["settlement_sync_audit.py", "settlement_verification.py"],
        "provenance": "BROKER_RECEIPT_MISSING",
        "notes": "Nenhum comprovante oficial da corretora existe nos dados historicos ou em union_obs.json (51/51 ausentes).",
    },
}

# Auditoria objetiva (Ciclo 82) da documentacao XGlobal disponivel.
XGLOBAL_DOCUMENTATION_STATUS: dict[str, Any] = {
    "live_broker_connection_enabled": False,
    "public_feed_verified": {
        "rest_endpoints": ["/candles", "/symbols"],
        "websocket_events": ["symbol.price.update", "subscribed", "unsubscribed", "error"],
        "source_module": "backend/app/xglobal.py",
        "provides_official_settlement": False,
    },
    "private_trade_api_documented": False,
    "missing_official_capabilities": [
        "trade_history_endpoint",
        "official_operation_id",
        "official_execution_price",
        "official_execution_timestamp",
        "official_settlement_price",
        "official_settlement_timestamp",
        "official_effective_payout",
        "official_final_outcome",
    ],
    "blocker_reason": (
        "XGLOBAL_DOCUMENTATION_MISSING: O usuario informou que a corretora disponibiliza "
        "API Token, porem nao existe especificacao tecnica publica verificavel de endpoints "
        "privados para historico de operacoes ou comprovantes de liquidacao. Nenhum endpoint "
        "foi inventado, nenhuma chamada privada foi tentada e o token do usuario nao foi utilizado."
    ),
}


def _canonical_json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_finite_positive(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v > 0.0


def _parse_iso_utc(ts: Any) -> datetime | None:
    if not isinstance(ts, str) or not ts.strip():
        return None
    raw = ts.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(timezone.utc)


def _normalize_direction(direction: Any) -> str | None:
    if not isinstance(direction, str):
        return None
    d = direction.strip().upper()
    if d in {"COMPRA", "CALL", "UP", "BUY"}:
        return "COMPRA"
    if d in {"VENDA", "PUT", "DOWN", "SELL"}:
        return "VENDA"
    return None


def _normalize_outcome(outcome: Any) -> str | None:
    if not isinstance(outcome, str):
        return None
    o = outcome.strip().upper()
    if o in {"WIN", "LOSS"}:
        return o
    if o in {"TIE", "DRAW", "EMPATE"}:
        return "TIE"
    return None


# =====================================================================
# CICLO 81 — MATRIZ DE PROVENIENCIA E CLASSIFICACAO DE ESTADOS
# =====================================================================


def classify_provenance_state(
    *,
    has_feed_price: bool = False,
    has_closed_candle: bool = False,
    has_theoretical_outcome: bool = False,
    has_broker_receipt: bool = False,
    broker_receipt_verified: bool = False,
    has_conflict: bool = False,
    data_corrupted_or_missing: bool = False,
) -> str:
    """Classifica explicitamente o estado de proveniencia em exatamente um dos 6 estados obrigatorios.

    Nunca promove resultado calculado internamente para BROKER_VERIFIED.
    """
    if has_conflict:
        return "CONFLICTING_EVIDENCE"
    if data_corrupted_or_missing:
        return "UNVERIFIABLE"
    if has_broker_receipt and broker_receipt_verified:
        return "BROKER_VERIFIED"
    if has_theoretical_outcome and not has_broker_receipt:
        return "BROKER_RECEIPT_MISSING"
    if has_feed_price or has_closed_candle:
        if has_theoretical_outcome:
            return "THEORETICAL_ONLY"
        return "FEED_DERIVED"
    if has_theoretical_outcome:
        return "THEORETICAL_ONLY"
    return "UNVERIFIABLE"


def build_provenance_matrix(
    record: Mapping[str, Any],
    *,
    broker_receipt: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Constroi a matriz de proveniencia de 7 camadas para um registro do TITAN."""
    feed_price = record.get("observed_feed_price")
    candle_close = record.get("closed_candle_close", record.get("entry_close"))
    theo_entry = record.get("theoretical_entry_price", record.get("entry_close"))
    theo_expiry = record.get("expiry_price", record.get("exit_close"))
    internal_outcome = record.get("recorded_outcome", record.get("result"))

    has_feed = _is_finite_positive(feed_price)
    has_candle = _is_finite_positive(candle_close)
    has_entry = _is_finite_positive(theo_entry)
    has_expiry = _is_finite_positive(theo_expiry)
    norm_internal = _normalize_outcome(internal_outcome)
    has_internal_outcome = norm_internal is not None

    has_receipt = isinstance(broker_receipt, Mapping) and bool(broker_receipt.get("receipt_id"))
    norm_official = _normalize_outcome(broker_receipt.get("official_outcome")) if has_receipt else None
    receipt_valid = bool(
        has_receipt
        and norm_official is not None
        and _is_finite_positive(broker_receipt.get("execution_price"))
        and _is_finite_positive(broker_receipt.get("settlement_price"))
    )

    conflict = bool(
        receipt_valid
        and has_internal_outcome
        and norm_official != norm_internal
    )
    corrupted = not (has_feed or has_candle or has_entry or has_expiry or has_internal_outcome or has_receipt)

    overall_state = classify_provenance_state(
        has_feed_price=has_feed,
        has_closed_candle=has_candle,
        has_theoretical_outcome=has_internal_outcome,
        has_broker_receipt=has_receipt,
        broker_receipt_verified=receipt_valid,
        has_conflict=conflict,
        data_corrupted_or_missing=corrupted,
    )

    layers = {
        "feed_observed_price": {
            "value": float(feed_price) if has_feed else None,
            "available": has_feed,
            "source": "xglobal_public_ws_or_rest" if has_feed else None,
            "is_official_settlement": False,
            "state": "FEED_DERIVED" if has_feed else "UNVERIFIABLE",
        },
        "closed_candle_price": {
            "value": float(candle_close) if has_candle else None,
            "available": has_candle,
            "source": "titan_closed_candle_aggregator" if has_candle else None,
            "is_official_settlement": False,
            "state": "FEED_DERIVED" if has_candle else "UNVERIFIABLE",
        },
        "theoretical_entry_price": {
            "value": float(theo_entry) if has_entry else None,
            "available": has_entry,
            "source": "titan_internal_entry_model" if has_entry else None,
            "is_official_settlement": False,
            "state": "THEORETICAL_ONLY" if has_entry else "UNVERIFIABLE",
        },
        "theoretical_expiry_price": {
            "value": float(theo_expiry) if has_expiry else None,
            "available": has_expiry,
            "source": "titan_internal_expiry_model" if has_expiry else None,
            "is_official_settlement": False,
            "state": "THEORETICAL_ONLY" if has_expiry else "UNVERIFIABLE",
        },
        "titan_calculated_outcome": {
            "value": norm_internal,
            "available": has_internal_outcome,
            "source": "titan_internal_settlement_calculator" if has_internal_outcome else None,
            "is_official_settlement": False,
            "state": "THEORETICAL_ONLY" if has_internal_outcome else "UNVERIFIABLE",
        },
        "official_broker_outcome": {
            "value": norm_official if receipt_valid else None,
            "available": receipt_valid,
            "source": str(broker_receipt.get("source_origin")) if receipt_valid and broker_receipt else None,
            "is_official_settlement": receipt_valid and not conflict,
            "state": (
                "CONFLICTING_EVIDENCE"
                if conflict
                else ("BROKER_VERIFIED" if receipt_valid else "BROKER_RECEIPT_MISSING")
            ),
        },
        "unverifiable_outcome": {
            "value": None,
            "available": not receipt_valid,
            "source": None,
            "is_official_settlement": False,
            "state": "UNVERIFIABLE" if corrupted else ("BROKER_RECEIPT_MISSING" if not receipt_valid else "BROKER_VERIFIED"),
        },
    }

    return {
        "overall_state": overall_state,
        "is_officially_verified": overall_state == "BROKER_VERIFIED",
        "internal_presented_as_official": False,
        "missing_values_assumed": False,
        "layers": layers,
    }


# =====================================================================
# CICLO 82 — INTERFACE ABSTRATA DE IMPORTACAO DE COMPROVANTES
# =====================================================================


class BrokerReceiptAdapter(ABC):
    """Interface abstrata para futura fonte documentada e validada de comprovantes.

    Nao mantem nenhuma conexao ativa com a corretora e nao assume formato de wire antecipadamente.
    """

    @property
    @abstractmethod
    def source_name(self) -> str:
        """Identificador da origem dos comprovantes."""

    @property
    @abstractmethod
    def is_documented(self) -> bool:
        """Indica se existe especificacao oficial verificavel da fonte."""

    @property
    def live_connection_enabled(self) -> bool:
        """Sempre False enquanto nao houver aprovacao e documentacao oficial."""
        return False

    @abstractmethod
    def fetch_raw_receipts(
        self,
        *,
        since_utc: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Coleta payloads brutos de uma fonte documentada e autorizada."""

    @abstractmethod
    def normalize_receipt(self, raw_payload: Mapping[str, Any]) -> dict[str, Any]:
        """Converte payload bruto especifico da fonte para o schema canonico do importador."""


AbstractBrokerReceiptSource = BrokerReceiptAdapter


class UndocumentedXGlobalPlaceholderAdapter(BrokerReceiptAdapter):
    """Adaptador fail-closed documentando a ausencia de especificacao publica privada da XGlobal."""

    @property
    def source_name(self) -> str:
        return "xglobal_undocumented_placeholder"

    @property
    def is_documented(self) -> bool:
        return False

    def fetch_raw_receipts(
        self,
        *,
        since_utc: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError(XGLOBAL_DOCUMENTATION_STATUS["blocker_reason"])

    def normalize_receipt(self, raw_payload: Mapping[str, Any]) -> dict[str, Any]:
        raise NotImplementedError(XGLOBAL_DOCUMENTATION_STATUS["blocker_reason"])


# =====================================================================
# CICLO 83 — IMPORTACAO E VALIDACAO ISOLADA DE COMPROVANTES
# =====================================================================


@dataclass(frozen=True)
class BrokerReceiptRecord:
    receipt_id: str
    operation_id: str
    symbol: str
    direction: str
    timeframe: str
    execution_time_utc: str
    settlement_time_utc: str
    execution_price: float
    settlement_price: float
    effective_payout: float
    official_outcome: str
    source_origin: str
    content_sha256: str
    raw_payload_json: str
    imported_at_utc: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "operation_id": self.operation_id,
            "symbol": self.symbol,
            "direction": self.direction,
            "timeframe": self.timeframe,
            "execution_time_utc": self.execution_time_utc,
            "settlement_time_utc": self.settlement_time_utc,
            "execution_price": self.execution_price,
            "settlement_price": self.settlement_price,
            "effective_payout": self.effective_payout,
            "official_outcome": self.official_outcome,
            "source_origin": self.source_origin,
            "content_sha256": self.content_sha256,
            "imported_at_utc": self.imported_at_utc,
        }


class BrokerReceiptImporter:
    """Modulo isolado para importar, validar e auditar comprovantes oficiais de liquidacao."""

    REQUIRED_FIELDS: tuple[str, ...] = (
        "receipt_id",
        "operation_id",
        "symbol",
        "direction",
        "timeframe",
        "execution_time_utc",
        "settlement_time_utc",
        "execution_price",
        "settlement_price",
        "effective_payout",
        "official_outcome",
    )

    def __init__(
        self,
        *,
        attestation_verifier: Callable[[bytes, str], bool] | None = None,
    ) -> None:
        # Sem verificador independente configurado, nenhum payload pode receber
        # o estado BROKER_VERIFIED. SHA-256 sozinho prova integridade dos bytes,
        # nao a identidade do emissor.
        self._attestation_verifier = attestation_verifier
        self._by_receipt_id: dict[str, BrokerReceiptRecord] = {}
        self._by_operation_id: dict[str, BrokerReceiptRecord] = {}
        self._audit_trail: list[dict[str, Any]] = []

    @property
    def audit_trail(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._audit_trail)

    @property
    def records(self) -> tuple[BrokerReceiptRecord, ...]:
        return tuple(self._by_receipt_id.values())

    def _log_audit(self, event: str, status: str, details: dict[str, Any]) -> None:
        self._audit_trail.append(
            {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "event": event,
                "status": status,
                "details": details,
            }
        )

    def verify_content_integrity(self, receipt_id: str, raw_content: str | bytes) -> bool:
        rec = self._by_receipt_id.get(receipt_id)
        if rec is None:
            return False
        raw_bytes = raw_content.encode("utf-8") if isinstance(raw_content, str) else bytes(raw_content)
        ok = _sha256_bytes(raw_bytes) == rec.content_sha256
        self._log_audit(
            "INTEGRITY_CHECK",
            "OK" if ok else "TAMPERED_CONTENT",
            {"receipt_id": receipt_id, "expected_sha256": rec.content_sha256, "actual_sha256": _sha256_bytes(raw_bytes)},
        )
        return ok

    def import_receipt(
        self,
        raw_content: str | bytes | Mapping[str, Any] | None,
        *,
        source_origin: str,
        expected_sha256: str | None = None,
        expected_context: Mapping[str, Any] | None = None,
        price_tol_bps: float = 2.0,
    ) -> dict[str, Any]:
        """Valida e importa um comprovante sem criar registros falsos nem sobrescrever originais."""
        if raw_content is None:
            self._log_audit("IMPORT", "BROKER_RECEIPT_MISSING", {"source_origin": source_origin})
            return {
                "accepted": False,
                "status": "BROKER_RECEIPT_MISSING",
                "errors": ["MISSING_RECEIPT_PAYLOAD"],
                "provenance_state": "BROKER_RECEIPT_MISSING",
            }

        if not isinstance(source_origin, str) or not source_origin.strip():
            self._log_audit("IMPORT", "INVALID_SCHEMA", {"error": "MISSING_SOURCE_ORIGIN"})
            return {
                "accepted": False,
                "status": "INVALID_SCHEMA",
                "errors": ["MISSING_SOURCE_ORIGIN"],
                "provenance_state": "UNVERIFIABLE",
            }

        if isinstance(raw_content, bytes):
            raw_bytes = raw_content
            try:
                payload = json.loads(raw_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._log_audit("IMPORT", "INVALID_SCHEMA", {"error": "CORRUPTED_JSON_BYTES"})
                return {
                    "accepted": False,
                    "status": "INVALID_SCHEMA",
                    "errors": ["CORRUPTED_JSON_BYTES"],
                    "provenance_state": "UNVERIFIABLE",
                }
        elif isinstance(raw_content, str):
            raw_bytes = raw_content.encode("utf-8")
            try:
                payload = json.loads(raw_content)
            except json.JSONDecodeError:
                self._log_audit("IMPORT", "INVALID_SCHEMA", {"error": "CORRUPTED_JSON_STRING"})
                return {
                    "accepted": False,
                    "status": "INVALID_SCHEMA",
                    "errors": ["CORRUPTED_JSON_STRING"],
                    "provenance_state": "UNVERIFIABLE",
                }
        elif isinstance(raw_content, Mapping):
            payload = dict(raw_content)
            raw_bytes = _canonical_json_bytes(payload)
        else:
            self._log_audit("IMPORT", "INVALID_SCHEMA", {"error": "UNSUPPORTED_PAYLOAD_TYPE"})
            return {
                "accepted": False,
                "status": "INVALID_SCHEMA",
                "errors": ["UNSUPPORTED_PAYLOAD_TYPE"],
                "provenance_state": "UNVERIFIABLE",
            }

        if not isinstance(payload, dict):
            self._log_audit("IMPORT", "INVALID_SCHEMA", {"error": "PAYLOAD_NOT_OBJECT"})
            return {
                "accepted": False,
                "status": "INVALID_SCHEMA",
                "errors": ["PAYLOAD_NOT_OBJECT"],
                "provenance_state": "UNVERIFIABLE",
            }

        content_sha256 = _sha256_bytes(raw_bytes)

        # A origem textual e o hash fornecido pelo proprio chamador nao autenticam
        # o emissor. Exigir verificador independente (p.ex. assinatura/documento
        # validado por chave oficial obtida de fonte confiavel). Por padrao: fail-closed.
        attestation_ok = False
        if self._attestation_verifier is not None:
            try:
                attestation_ok = self._attestation_verifier(raw_bytes, source_origin.strip()) is True
            except Exception:
                attestation_ok = False
        if not attestation_ok:
            self._log_audit(
                "IMPORT",
                "UNVERIFIABLE_SOURCE",
                {"source_origin": source_origin.strip(), "content_sha256": content_sha256},
            )
            return {
                "accepted": False,
                "status": "UNVERIFIABLE_SOURCE",
                "errors": ["INDEPENDENT_SOURCE_ATTESTATION_MISSING_OR_INVALID"],
                "content_sha256": content_sha256,
                "provenance_state": "UNVERIFIABLE",
            }

        if expected_sha256 is not None and content_sha256 != str(expected_sha256).strip().lower():
            self._log_audit(
                "IMPORT",
                "TAMPERED_CONTENT",
                {"expected_sha256": expected_sha256, "actual_sha256": content_sha256},
            )
            return {
                "accepted": False,
                "status": "TAMPERED_CONTENT",
                "errors": ["SHA256_MISMATCH"],
                "content_sha256": content_sha256,
                "provenance_state": "CONFLICTING_EVIDENCE",
            }

        errors: list[str] = []
        for field in self.REQUIRED_FIELDS:
            val = payload.get(field)
            if val is None or (isinstance(val, str) and not val.strip()):
                errors.append(f"MISSING_FIELD:{field}")

        if errors:
            self._log_audit("IMPORT", "INCOMPLETE_RECEIPT", {"errors": errors, "content_sha256": content_sha256})
            return {
                "accepted": False,
                "status": "INCOMPLETE_RECEIPT",
                "errors": errors,
                "content_sha256": content_sha256,
                "provenance_state": "UNVERIFIABLE",
            }

        exec_dt = _parse_iso_utc(payload["execution_time_utc"])
        settle_dt = _parse_iso_utc(payload["settlement_time_utc"])
        if exec_dt is None:
            errors.append("INVALID_OR_NAIVE_EXECUTION_TIME")
        if settle_dt is None:
            errors.append("INVALID_OR_NAIVE_SETTLEMENT_TIME")
        if exec_dt is not None and settle_dt is not None and settle_dt <= exec_dt:
            errors.append("INCONSISTENT_TIMESTAMPS:settlement_before_or_equal_execution")

        norm_dir = _normalize_direction(payload["direction"])
        if norm_dir is None:
            errors.append("INVALID_DIRECTION")
        norm_out = _normalize_outcome(payload["official_outcome"])
        if norm_out is None:
            errors.append("INVALID_OFFICIAL_OUTCOME")
        if not _is_finite_positive(payload["execution_price"]):
            errors.append("INVALID_EXECUTION_PRICE")
        if not _is_finite_positive(payload["settlement_price"]):
            errors.append("INVALID_SETTLEMENT_PRICE")
        if not _is_finite_positive(payload["effective_payout"]) or float(payload["effective_payout"]) > 2.0:
            errors.append("INVALID_EFFECTIVE_PAYOUT")

        if errors:
            self._log_audit("IMPORT", "INVALID_SCHEMA", {"errors": errors, "content_sha256": content_sha256})
            return {
                "accepted": False,
                "status": "INVALID_SCHEMA",
                "errors": errors,
                "content_sha256": content_sha256,
                "provenance_state": "UNVERIFIABLE",
            }

        receipt_id = str(payload["receipt_id"]).strip()
        operation_id = str(payload["operation_id"]).strip()
        symbol = str(payload["symbol"]).strip()
        timeframe = str(payload["timeframe"]).strip()
        exec_price = float(payload["execution_price"])
        settle_price = float(payload["settlement_price"])
        payout = float(payload["effective_payout"])

        # Deteccao de duplicidade e conflito preservando registro original imutavel
        existing_by_rid = self._by_receipt_id.get(receipt_id)
        existing_by_op = self._by_operation_id.get(operation_id)
        existing = existing_by_rid or existing_by_op
        if existing is not None:
            same_core = (
                existing.operation_id == operation_id
                and existing.symbol == symbol
                and existing.direction == norm_dir
                and existing.official_outcome == norm_out
                and math.isclose(existing.execution_price, exec_price, rel_tol=1e-9)
                and math.isclose(existing.settlement_price, settle_price, rel_tol=1e-9)
                and math.isclose(existing.effective_payout, payout, rel_tol=1e-9)
            )
            if same_core:
                self._log_audit(
                    "IMPORT",
                    "DUPLICATE_RECEIPT",
                    {"receipt_id": receipt_id, "operation_id": operation_id, "original_receipt_id": existing.receipt_id},
                )
                return {
                    "accepted": False,
                    "status": "DUPLICATE_RECEIPT",
                    "errors": ["DUPLICATE_RECEIPT"],
                    "original_receipt_id": existing.receipt_id,
                    "content_sha256": content_sha256,
                    "provenance_state": "BROKER_VERIFIED",
                }
            self._log_audit(
                "IMPORT",
                "CONFLICTING_RECEIPT",
                {
                    "receipt_id": receipt_id,
                    "operation_id": operation_id,
                    "existing_outcome": existing.official_outcome,
                    "incoming_outcome": norm_out,
                },
            )
            return {
                "accepted": False,
                "status": "CONFLICTING_RECEIPT",
                "errors": ["CONFLICTING_RECEIPT_FOR_OPERATION"],
                "original_receipt_id": existing.receipt_id,
                "content_sha256": content_sha256,
                "provenance_state": "CONFLICTING_EVIDENCE",
            }

        # Validacao opcional contra contexto interno (separando resultado teorico de oficial)
        context_mismatches: list[str] = []
        if expected_context is not None:
            exp_sym = expected_context.get("symbol")
            if exp_sym and str(exp_sym).strip() != symbol:
                context_mismatches.append("MISMATCHED_ASSET")
            exp_entry = expected_context.get("entry_close", expected_context.get("theoretical_entry_price"))
            if _is_finite_positive(exp_entry):
                bps = abs(exec_price - float(exp_entry)) / float(exp_entry) * 10_000.0
                if bps > price_tol_bps:
                    context_mismatches.append("MISMATCHED_ENTRY")
            exp_exit = expected_context.get("exit_close", expected_context.get("expiry_price"))
            if _is_finite_positive(exp_exit):
                bps = abs(settle_price - float(exp_exit)) / float(exp_exit) * 10_000.0
                if bps > price_tol_bps:
                    context_mismatches.append("MISMATCHED_EXPIRY")
            exp_out = _normalize_outcome(expected_context.get("result", expected_context.get("recorded_outcome")))
            if exp_out is not None and exp_out != norm_out:
                context_mismatches.append("CONFLICTING_OUTCOME")

        record = BrokerReceiptRecord(
            receipt_id=receipt_id,
            operation_id=operation_id,
            symbol=symbol,
            direction=norm_dir,
            timeframe=timeframe,
            execution_time_utc=exec_dt.isoformat(),
            settlement_time_utc=settle_dt.isoformat(),
            execution_price=exec_price,
            settlement_price=settle_price,
            effective_payout=payout,
            official_outcome=norm_out,
            source_origin=source_origin.strip(),
            content_sha256=content_sha256,
            raw_payload_json=raw_bytes.decode("utf-8"),
            imported_at_utc=datetime.now(timezone.utc).isoformat(),
        )

        if context_mismatches:
            self._log_audit(
                "IMPORT",
                "CONFLICTING_EVIDENCE",
                {"receipt_id": receipt_id, "operation_id": operation_id, "mismatches": context_mismatches},
            )
            return {
                "accepted": False,
                "status": "CONFLICTING_EVIDENCE",
                "errors": context_mismatches,
                "record": record.to_dict(),
                "content_sha256": content_sha256,
                "provenance_state": "CONFLICTING_EVIDENCE",
            }

        self._by_receipt_id[receipt_id] = record
        self._by_operation_id[operation_id] = record
        self._log_audit(
            "IMPORT",
            "ACCEPTED",
            {"receipt_id": receipt_id, "operation_id": operation_id, "content_sha256": content_sha256},
        )
        return {
            "accepted": True,
            "status": "ACCEPTED",
            "errors": [],
            "record": record.to_dict(),
            "content_sha256": content_sha256,
            "provenance_state": "BROKER_VERIFIED",
        }


# =====================================================================
# CICLO 84 — RECONCILIACAO TEMPORAL E FINANCEIRA NAO-DESTRUTIVA
# =====================================================================


class SettlementReconciler:
    """Reconcilia decisao, candle fechado, entrada, expiracao, resultado interno e comprovante oficial.

    Estritamente nao-destrutivo: nunca modifica os registros originais recebidos.
    """

    def reconcile(
        self,
        internal_records: Sequence[Mapping[str, Any]],
        receipts: Sequence[BrokerReceiptRecord | Mapping[str, Any]] = (),
        *,
        price_tol_bps: float = 2.0,
        time_tol_ms: int = 2_000,
        payout_tol: float = 1e-4,
    ) -> dict[str, Any]:
        # Indexar comprovantes por operation_id detectando duplicidade de comprovante
        receipt_map: dict[str, dict[str, Any]] = {}
        duplicate_receipt_ops: set[str] = set()
        for r in receipts:
            rd = r.to_dict() if isinstance(r, BrokerReceiptRecord) else dict(r)
            op_id = str(rd.get("operation_id") or "").strip()
            if not op_id:
                continue
            if op_id in receipt_map:
                duplicate_receipt_ops.add(op_id)
            else:
                receipt_map[op_id] = rd

        seen_internal_ids: set[str] = set()
        matched_receipt_ops: set[str] = set()
        issue_counts: dict[str, int] = {
            "PRICE_DIVERGENCE": 0,
            "TEMPORAL_DIVERGENCE": 0,
            "DIRECTION_DIVERGENCE": 0,
            "PAYOUT_MISMATCH": 0,
            "BROKER_RECEIPT_MISSING": 0,
            "DUPLICATE_RECORD": 0,
            "UNRECONCILED_OPERATION": 0,
        }
        provenance_summary: dict[str, int] = {s: 0 for s in PROVENANCE_STATES}

        reconciled_count = 0
        partially_reconciled_count = 0
        conflicting_count = 0
        unverified_count = 0
        detailed_records: list[dict[str, Any]] = []

        for idx, rec in enumerate(internal_records):
            rec_id = str(rec.get("id", rec.get("operation_id", f"row_{idx}")))
            op_key = str(rec.get("operation_id") or rec.get("trade_id") or rec_id).strip()
            issues: list[str] = []

            if rec_id in seen_internal_ids:
                issues.append("DUPLICATE_RECORD")
                issue_counts["DUPLICATE_RECORD"] += 1
            seen_internal_ids.add(rec_id)

            # Checagem temporal interna (decisao vs bucket vs expiracao)
            decided_ms = rec.get("decided_at_ms")
            due_ms = rec.get("due_at_ms")
            settled_ms = rec.get("settled_at_ms")
            if isinstance(decided_ms, (int, float)) and isinstance(due_ms, (int, float)):
                if float(due_ms) <= float(decided_ms):
                    issues.append("TEMPORAL_DIVERGENCE")
            if isinstance(due_ms, (int, float)) and isinstance(settled_ms, (int, float)):
                if float(settled_ms) < float(due_ms) - time_tol_ms:
                    if "TEMPORAL_DIVERGENCE" not in issues:
                        issues.append("TEMPORAL_DIVERGENCE")

            receipt = receipt_map.get(op_key)
            if receipt is None:
                issues.append("BROKER_RECEIPT_MISSING")
                issue_counts["BROKER_RECEIPT_MISSING"] += 1
                if "TEMPORAL_DIVERGENCE" in issues:
                    issue_counts["TEMPORAL_DIVERGENCE"] += 1
                prov = build_provenance_matrix(rec, broker_receipt=None)
                pstate = prov["overall_state"]
                provenance_summary[pstate] = provenance_summary.get(pstate, 0) + 1
                status = "CONFLICTING" if "DUPLICATE_RECORD" in issues else "UNVERIFIED"
                if status == "CONFLICTING":
                    conflicting_count += 1
                else:
                    unverified_count += 1
                detailed_records.append(
                    {
                        "record_id": rec_id,
                        "operation_key": op_key,
                        "status": status,
                        "provenance_state": pstate,
                        "issues": issues,
                    }
                )
                continue

            matched_receipt_ops.add(op_key)
            if op_key in duplicate_receipt_ops and "DUPLICATE_RECORD" not in issues:
                issues.append("DUPLICATE_RECORD")
                issue_counts["DUPLICATE_RECORD"] += 1

            # 1. Ativo
            rec_sym = str(rec.get("symbol") or "").strip()
            rcpt_sym = str(receipt.get("symbol") or "").strip()
            if rec_sym and rcpt_sym and rec_sym != rcpt_sym:
                issues.append("UNRECONCILED_OPERATION")
                issue_counts["UNRECONCILED_OPERATION"] += 1

            # 2. Direcao
            rec_dir = _normalize_direction(rec.get("direction"))
            rcpt_dir = _normalize_direction(receipt.get("direction"))
            if rec_dir and rcpt_dir and rec_dir != rcpt_dir:
                issues.append("DIRECTION_DIVERGENCE")
                issue_counts["DIRECTION_DIVERGENCE"] += 1

            # 3. Preco (entrada e expiracao)
            price_div = False
            for int_key, rcpt_key in (("entry_close", "execution_price"), ("exit_close", "settlement_price")):
                v_int = rec.get(int_key)
                v_rcpt = receipt.get(rcpt_key)
                if _is_finite_positive(v_int) and _is_finite_positive(v_rcpt):
                    bps = abs(float(v_int) - float(v_rcpt)) / float(v_rcpt) * 10_000.0
                    if bps > price_tol_bps:
                        price_div = True
            if price_div:
                issues.append("PRICE_DIVERGENCE")
                issue_counts["PRICE_DIVERGENCE"] += 1

            # 4. Temporal (decided_at_ms vs execution_time_utc)
            rcpt_exec_dt = _parse_iso_utc(receipt.get("execution_time_utc"))
            if rcpt_exec_dt is not None and isinstance(decided_ms, (int, float)):
                rcpt_exec_ms = int(rcpt_exec_dt.timestamp() * 1000)
                if abs(int(decided_ms) - rcpt_exec_ms) > time_tol_ms:
                    if "TEMPORAL_DIVERGENCE" not in issues:
                        issues.append("TEMPORAL_DIVERGENCE")
            if "TEMPORAL_DIVERGENCE" in issues:
                issue_counts["TEMPORAL_DIVERGENCE"] += 1

            # 5. Payout
            int_payout = rec.get("payout")
            if int_payout is None and isinstance(rec.get("hypothetical_pnl"), (int, float)) and float(rec["hypothetical_pnl"]) > 0:
                int_payout = float(rec["hypothetical_pnl"])
            rcpt_payout = receipt.get("effective_payout")
            if _is_finite_positive(int_payout) and _is_finite_positive(rcpt_payout):
                if abs(float(int_payout) - float(rcpt_payout)) > payout_tol:
                    issues.append("PAYOUT_MISMATCH")
                    issue_counts["PAYOUT_MISMATCH"] += 1

            # 6. Resultado interno vs oficial
            int_out = _normalize_outcome(rec.get("result", rec.get("recorded_outcome")))
            rcpt_out = _normalize_outcome(receipt.get("official_outcome"))
            outcome_conflict = bool(int_out and rcpt_out and int_out != rcpt_out)

            prov = build_provenance_matrix(rec, broker_receipt=receipt)
            pstate = "CONFLICTING_EVIDENCE" if (outcome_conflict or any(i in issues for i in ("DIRECTION_DIVERGENCE", "UNRECONCILED_OPERATION", "DUPLICATE_RECORD"))) else prov["overall_state"]
            provenance_summary[pstate] = provenance_summary.get(pstate, 0) + 1

            if outcome_conflict or any(i in issues for i in ("DIRECTION_DIVERGENCE", "UNRECONCILED_OPERATION", "DUPLICATE_RECORD")):
                status = "CONFLICTING"
                conflicting_count += 1
            elif issues:
                status = "PARTIALLY_RECONCILED"
                partially_reconciled_count += 1
            else:
                status = "RECONCILED"
                reconciled_count += 1

            detailed_records.append(
                {
                    "record_id": rec_id,
                    "operation_key": op_key,
                    "status": status,
                    "provenance_state": pstate,
                    "internal_outcome": int_out,
                    "official_outcome": rcpt_out,
                    "outcome_conflict": outcome_conflict,
                    "issues": issues,
                }
            )

        orphan_receipts = [op for op in receipt_map if op not in matched_receipt_ops]
        if orphan_receipts:
            issue_counts["UNRECONCILED_OPERATION"] += len(orphan_receipts)

        total_records = len(internal_records)
        verifiable_pct = round(
            100.0 * (reconciled_count + partially_reconciled_count) / total_records,
            4,
        ) if total_records > 0 else 0.0

        return {
            "total_records": total_records,
            "reconciled_count": reconciled_count,
            "partially_reconciled_count": partially_reconciled_count,
            "conflicting_count": conflicting_count,
            "unverified_count": unverified_count,
            "verifiable_pct": verifiable_pct,
            "orphan_receipts_count": len(orphan_receipts),
            "issue_counts": issue_counts,
            "provenance_summary": provenance_summary,
            "original_data_mutated": False,
            "records": detailed_records,
        }
