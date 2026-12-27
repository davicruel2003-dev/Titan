"""Motor de Execução Modular,agnóstico a corretora e auditável do TITAN VISION AI.

Características obrigatórias:
- 100% independente de corretora (sem dependência da XGlobal ou qualquer corretora externa).
- Travas permanentes de produção preservadas (REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, DECISION=AGUARDAR).
- Máquina de estados explícita com validação estrita de transições.
- Idempotência rigorosa por idempotency_key + SHA-256 do payload (proteção contra duplicidade e conflito).
- Registro de auditoria imutável (append-only) com encadeamento SHA-256 e triggers SQLite anti-UPDATE/DELETE.
- Reconciliação determinística com bloqueio automático (kill switch global) diante de inconsistências.
- Controle de concorrência (RLock + SQLite WAL + synchronous=FULL + busy_timeout=5000).
- Recuperação de estado após reinicialização e backup/restauração isolada com validação de integridade.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

# --- Travas permanentes e inegociáveis ---
REAL_ORDERS = 0
LIVE_EXECUTION = "DISABLED"
LIVE_BROKER_CONNECTION_ENABLED = False
LIVE_COLLECTION_ENABLED = False
XGLOBAL_DEPENDENCY_ENABLED = False
PAID_MANDATORY_DEPENDENCY = False
HOLDOUT = "FROZEN_AND_UNTOUCHED"
SYNTHETIC_DATA = "PROHIBITED"
MARTINGALE = "1.0x_HARD_BLOCKED"
DECISION = "AGUARDAR"

PERMANENT_EXECUTION_LOCKS: dict[str, Any] = {
    "REAL_ORDERS": REAL_ORDERS,
    "LIVE_EXECUTION": LIVE_EXECUTION,
    "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
    "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
    "XGLOBAL_DEPENDENCY_ENABLED": XGLOBAL_DEPENDENCY_ENABLED,
    "PAID_MANDATORY_DEPENDENCY": PAID_MANDATORY_DEPENDENCY,
    "HOLDOUT": HOLDOUT,
    "SYNTHETIC_DATA": SYNTHETIC_DATA,
    "MARTINGALE": MARTINGALE,
    "DECISION": DECISION,
}

GENESIS_HASH = "0" * 64
VALID_DIRECTIONS = frozenset({"CALL", "PUT"})
VALID_TIMEFRAMES = frozenset({"1m", "5m", "15m", "30m", "1h"})


class ExecutionMode(str, Enum):
    BLOCKED_PRODUCTION = "BLOCKED_PRODUCTION"
    HOMOLOGATION_SIMULATOR = "HOMOLOGATION_SIMULATOR"


class OperationState(str, Enum):
    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    SUBMITTED = "SUBMITTED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    SETTLED = "SETTLED"
    REJECTED = "REJECTED"
    TIMED_OUT = "TIMED_OUT"
    FAILED = "FAILED"
    RECONCILIATION_MISMATCH = "RECONCILIATION_MISMATCH"
    BLOCKED_BY_KILL_SWITCH = "BLOCKED_BY_KILL_SWITCH"
    BLOCKED_BY_POLICY = "BLOCKED_BY_POLICY"


IN_FLIGHT_STATES = frozenset(
    {
        OperationState.CREATED,
        OperationState.VALIDATED,
        OperationState.SUBMITTED,
        OperationState.ACKNOWLEDGED,
    }
)

TERMINAL_STATES = frozenset(
    {
        OperationState.SETTLED,
        OperationState.REJECTED,
        OperationState.TIMED_OUT,
        OperationState.FAILED,
        OperationState.RECONCILIATION_MISMATCH,
        OperationState.BLOCKED_BY_KILL_SWITCH,
        OperationState.BLOCKED_BY_POLICY,
    }
)

ALLOWED_TRANSITIONS: dict[OperationState, frozenset[OperationState]] = {
    OperationState.CREATED: frozenset(
        {
            OperationState.VALIDATED,
            OperationState.REJECTED,
            OperationState.BLOCKED_BY_KILL_SWITCH,
            OperationState.BLOCKED_BY_POLICY,
            OperationState.FAILED,
        }
    ),
    OperationState.VALIDATED: frozenset(
        {
            OperationState.SUBMITTED,
            OperationState.REJECTED,
            OperationState.BLOCKED_BY_KILL_SWITCH,
            OperationState.BLOCKED_BY_POLICY,
            OperationState.FAILED,
        }
    ),
    OperationState.SUBMITTED: frozenset(
        {
            OperationState.ACKNOWLEDGED,
            OperationState.SETTLED,
            OperationState.REJECTED,
            OperationState.TIMED_OUT,
            OperationState.FAILED,
            OperationState.RECONCILIATION_MISMATCH,
        }
    ),
    OperationState.ACKNOWLEDGED: frozenset(
        {
            OperationState.SETTLED,
            OperationState.REJECTED,
            OperationState.TIMED_OUT,
            OperationState.FAILED,
            OperationState.RECONCILIATION_MISMATCH,
        }
    ),
    OperationState.SETTLED: frozenset(),
    OperationState.REJECTED: frozenset(),
    OperationState.TIMED_OUT: frozenset(),
    OperationState.FAILED: frozenset(),
    OperationState.RECONCILIATION_MISMATCH: frozenset(),
    OperationState.BLOCKED_BY_KILL_SWITCH: frozenset(),
    OperationState.BLOCKED_BY_POLICY: frozenset(),
}


# --- Exceções específicas ---
class ExecutionEngineError(Exception):
    """Erro base do motor de execução."""


class LiveExecutionBlockedError(ExecutionEngineError):
    """Execução real bloqueada pelas travas permanentes de governança."""


class InvalidStateTransitionError(ExecutionEngineError):
    """Transição de estado ilegal na máquina de estados."""


class RequestIntegrityError(ExecutionEngineError):
    """Solicitação inválida ou violação de limites de risco/integridade."""


class IdempotencyConflictError(ExecutionEngineError):
    """Mesma idempotency_key reutilizada com payload divergente."""


class KillSwitchActiveError(ExecutionEngineError):
    """Operação bloqueada porque o kill switch global está ativo."""


class ReconciliationMismatchError(ExecutionEngineError):
    """Divergência detectada entre estado local e estado externo do adaptador."""


class AdapterCommunicationError(ExecutionEngineError):
    """Falha de comunicação com o adaptador."""


class AdapterTimeoutError(ExecutionEngineError):
    """Timeout durante chamada ao adaptador."""


class AdapterResponseInvalidError(ExecutionEngineError):
    """Resposta malformada ou inválida retornada pelo adaptador."""


def assert_valid_transition(from_state: OperationState, to_state: OperationState) -> None:
    allowed = ALLOWED_TRANSITIONS.get(from_state, frozenset())
    if to_state not in allowed:
        raise InvalidStateTransitionError(
            f"Transição inválida na máquina de estados: {from_state.value} -> {to_state.value}"
        )


def _now_ms() -> int:
    return int(time.time() * 1000)


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _compute_event_hash(
    prev_hash: str,
    operation_id: str | None,
    event_type: str,
    from_state: str | None,
    to_state: str | None,
    timestamp_ms: int,
    details_json: str,
) -> str:
    material = _canonical_json(
        {
            "prev_hash": prev_hash,
            "operation_id": operation_id,
            "event_type": event_type,
            "from_state": from_state,
            "to_state": to_state,
            "timestamp_ms": timestamp_ms,
            "details_json": details_json,
        }
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


# --- Contratos de entrada/saída ---
@dataclass(frozen=True)
class ExecutionRequest:
    idempotency_key: str
    symbol: str
    direction: str
    stake: float
    timeframe: str
    decision_id: str
    max_exposure_cap: float = 100.0
    martingale_multiplier: float = 1.0
    timeout_seconds: float = 5.0
    is_experimental_prediction: bool = False

    def normalized_direction(self) -> str:
        return str(self.direction or "").strip().upper()

    def payload_sha256(self) -> str:
        canonical = _canonical_json(
            {
                "symbol": str(self.symbol or "").strip().upper(),
                "direction": self.normalized_direction(),
                "stake": round(float(self.stake), 6),
                "timeframe": str(self.timeframe or "").strip(),
                "decision_id": str(self.decision_id or "").strip(),
                "max_exposure_cap": round(float(self.max_exposure_cap), 6),
                "martingale_multiplier": round(float(self.martingale_multiplier), 6),
                "is_experimental_prediction": bool(self.is_experimental_prediction),
            }
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AdapterSubmitResult:
    status: str  # "ACKNOWLEDGED" | "SETTLED" | "REJECTED"
    external_ref: str | None = None
    detail: str = ""
    raw_valid: bool = True


@dataclass(frozen=True)
class AdapterStatusResult:
    status: str  # "ACKNOWLEDGED" | "SETTLED" | "REJECTED" | "UNKNOWN" | "BLOCKED_BY_POLICY"
    external_ref: str | None = None
    detail: str = ""
    raw_valid: bool = True


@dataclass(frozen=True)
class AdapterCancelResult:
    cancelled: bool
    detail: str = ""


@dataclass(frozen=True)
class OperationRecord:
    operation_id: str
    idempotency_key: str
    payload_sha256: str
    symbol: str
    direction: str
    stake: float
    timeframe: str
    decision_id: str
    state: OperationState
    external_ref: str | None
    adapter_name: str
    is_simulated: bool
    error_code: str | None
    error_detail: str | None
    created_at_ms: int
    updated_at_ms: int
    settled_at_ms: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "idempotency_key": self.idempotency_key,
            "payload_sha256": self.payload_sha256,
            "symbol": self.symbol,
            "direction": self.direction,
            "stake": self.stake,
            "timeframe": self.timeframe,
            "decision_id": self.decision_id,
            "state": self.state.value,
            "external_ref": self.external_ref,
            "adapter_name": self.adapter_name,
            "is_simulated": self.is_simulated,
            "error_code": self.error_code,
            "error_detail": self.error_detail,
            "created_at_ms": self.created_at_ms,
            "updated_at_ms": self.updated_at_ms,
            "settled_at_ms": self.settled_at_ms,
        }


@dataclass(frozen=True)
class ExecutionResult:
    operation: OperationRecord
    replayed: bool = False
    blocked: bool = False
    message: str = ""


@dataclass(frozen=True)
class ReconciliationResult:
    operation_id: str
    matched: bool
    previous_state: OperationState
    new_state: OperationState
    external_status: str
    kill_switch_triggered: bool = False
    detail: str = ""


# --- Interface padronizada de adaptadores ---
class ExecutionAdapter(ABC):
    """Interface agnóstica a corretora para futura integração sem reconstruir o motor."""

    adapter_name: str = "abstract_adapter"
    is_simulated: bool = True

    @abstractmethod
    def submit(self, operation_id: str, request: ExecutionRequest) -> AdapterSubmitResult:
        raise NotImplementedError

    @abstractmethod
    def query_status(self, operation_id: str, external_ref: str | None) -> AdapterStatusResult:
        raise NotImplementedError

    @abstractmethod
    def cancel(self, operation_id: str, external_ref: str | None) -> AdapterCancelResult:
        raise NotImplementedError


class BlockedLiveAdapter(ExecutionAdapter):
    """Adaptador padrão de produção: bloqueia integralmente qualquer envio real."""

    adapter_name = "blocked_live_adapter"
    is_simulated = False

    def submit(self, operation_id: str, request: ExecutionRequest) -> AdapterSubmitResult:
        raise LiveExecutionBlockedError(
            "Execução real bloqueada pelas travas permanentes: "
            "REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, LIVE_BROKER_CONNECTION_ENABLED=False, DECISION=AGUARDAR."
        )

    def query_status(self, operation_id: str, external_ref: str | None) -> AdapterStatusResult:
        return AdapterStatusResult(
            status="BLOCKED_BY_POLICY",
            external_ref=external_ref,
            detail="LIVE_EXECUTION=DISABLED; nenhuma corretora conectada.",
            raw_valid=True,
        )

    def cancel(self, operation_id: str, external_ref: str | None) -> AdapterCancelResult:
        return AdapterCancelResult(cancelled=False, detail="LIVE_EXECUTION=DISABLED")


class HomologationSimulatorAdapter(ExecutionAdapter):
    """Simulador determinístico EXCLUSIVO para homologação isolada.

    SIMULATION_HOMOLOGATION_ONLY: nunca conecta corretora, nunca envia ordens reais
    e nunca apresenta resultados simulados como resultados reais.
    """

    SIMULATION_HOMOLOGATION_ONLY = True
    adapter_name = "homologation_simulator_adapter"
    is_simulated = True

    def __init__(self, *, default_outcome: str = "settle"):
        self._lock = threading.RLock()
        self.default_outcome = default_outcome
        self._scripted: dict[str, str] = {}
        self._reconcile_overrides: dict[str, str] = {}
        self._external_store: dict[str, dict[str, Any]] = {}
        self.submit_call_count = 0
        self.query_call_count = 0
        self.calls_by_key: dict[str, int] = {}

    def script_key(self, idempotency_key: str, outcome: str) -> None:
        with self._lock:
            self._scripted[idempotency_key] = outcome

    def script_reconcile(self, operation_id: str, external_status: str) -> None:
        with self._lock:
            self._reconcile_overrides[operation_id] = external_status

    def submit(self, operation_id: str, request: ExecutionRequest) -> AdapterSubmitResult:
        with self._lock:
            self.submit_call_count += 1
            self.calls_by_key[request.idempotency_key] = (
                self.calls_by_key.get(request.idempotency_key, 0) + 1
            )
            outcome = self._scripted.get(request.idempotency_key, self.default_outcome)
            ext_ref = f"sim_ref_{operation_id}"

            if outcome == "timeout":
                raise AdapterTimeoutError(f"SIMULATION_TIMEOUT after {request.timeout_seconds}s")
            if outcome == "comm_error":
                raise AdapterCommunicationError("SIMULATION_COMMUNICATION_FAILURE: connection reset")
            if outcome == "invalid_response":
                return AdapterSubmitResult(
                    status="GARBAGE_INVALID_STATUS",
                    external_ref="",
                    detail="SIMULATION_MALFORMED_PAYLOAD",
                    raw_valid=False,
                )
            if outcome == "reject":
                self._external_store[operation_id] = {"status": "REJECTED", "external_ref": ext_ref}
                return AdapterSubmitResult(
                    status="REJECTED",
                    external_ref=ext_ref,
                    detail="SIMULATION_REJECTED",
                    raw_valid=True,
                )
            if outcome == "ack_only":
                self._external_store[operation_id] = {"status": "ACKNOWLEDGED", "external_ref": ext_ref}
                return AdapterSubmitResult(
                    status="ACKNOWLEDGED",
                    external_ref=ext_ref,
                    detail="SIMULATION_ACKNOWLEDGED_PENDING_SETTLE",
                    raw_valid=True,
                )
            if outcome == "reconcile_mismatch":
                self._external_store[operation_id] = {"status": "UNKNOWN", "external_ref": ext_ref}
                return AdapterSubmitResult(
                    status="ACKNOWLEDGED",
                    external_ref=ext_ref,
                    detail="SIMULATION_ACK_THEN_DIVERGENT",
                    raw_valid=True,
                )
            if outcome == "settle_on_reconcile":
                self._external_store[operation_id] = {"status": "SETTLED", "external_ref": ext_ref}
                return AdapterSubmitResult(
                    status="ACKNOWLEDGED",
                    external_ref=ext_ref,
                    detail="SIMULATION_ACK_WILL_SETTLE_ON_RECONCILE",
                    raw_valid=True,
                )

            # default: "settle"
            self._external_store[operation_id] = {"status": "SETTLED", "external_ref": ext_ref}
            return AdapterSubmitResult(
                status="SETTLED",
                external_ref=ext_ref,
                detail="SIMULATION_SETTLED_OK",
                raw_valid=True,
            )

    def query_status(self, operation_id: str, external_ref: str | None) -> AdapterStatusResult:
        with self._lock:
            self.query_call_count += 1
            if operation_id in self._reconcile_overrides:
                forced = self._reconcile_overrides[operation_id]
                return AdapterStatusResult(
                    status=forced,
                    external_ref=external_ref,
                    detail=f"SIMULATION_FORCED_RECONCILE:{forced}",
                    raw_valid=(forced in {"ACKNOWLEDGED", "SETTLED", "REJECTED", "UNKNOWN"}),
                )
            rec = self._external_store.get(operation_id)
            if rec is None:
                return AdapterStatusResult(
                    status="UNKNOWN",
                    external_ref=external_ref,
                    detail="SIMULATION_UNKNOWN_OPERATION",
                    raw_valid=True,
                )
            return AdapterStatusResult(
                status=str(rec["status"]),
                external_ref=rec.get("external_ref") or external_ref,
                detail="SIMULATION_STATUS_QUERY_OK",
                raw_valid=True,
            )

    def cancel(self, operation_id: str, external_ref: str | None) -> AdapterCancelResult:
        with self._lock:
            rec = self._external_store.get(operation_id)
            if rec and rec["status"] == "ACKNOWLEDGED":
                rec["status"] = "REJECTED"
                return AdapterCancelResult(cancelled=True, detail="SIMULATION_CANCELLED")
            return AdapterCancelResult(cancelled=False, detail="SIMULATION_NOT_CANCELLABLE")


# --- Motor de Execução Principal ---
class ExecutionEngine:
    """Motor de execução modular persistido em SQLite WAL com auditoria imutável e kill switch."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        mode: ExecutionMode = ExecutionMode.BLOCKED_PRODUCTION,
        adapter: ExecutionAdapter | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.mode = mode
        if adapter is not None:
            self.adapter = adapter
        elif mode == ExecutionMode.HOMOLOGATION_SIMULATOR:
            self.adapter = HomologationSimulatorAdapter()
        else:
            self.adapter = BlockedLiveAdapter()

        # Garantia extra: em modo BLOCKED_PRODUCTION nunca permitir adaptador diferente de bloqueado
        if self.mode == ExecutionMode.BLOCKED_PRODUCTION and self.adapter.is_simulated:
            self.adapter = BlockedLiveAdapter()

        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level="IMMEDIATE")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS execution_operations (
                        operation_id TEXT PRIMARY KEY,
                        idempotency_key TEXT UNIQUE NOT NULL,
                        payload_sha256 TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        direction TEXT NOT NULL,
                        stake REAL NOT NULL,
                        timeframe TEXT NOT NULL,
                        decision_id TEXT NOT NULL,
                        state TEXT NOT NULL,
                        external_ref TEXT,
                        adapter_name TEXT NOT NULL,
                        is_simulated INTEGER NOT NULL,
                        error_code TEXT,
                        error_detail TEXT,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        settled_at_ms INTEGER
                    );

                    CREATE INDEX IF NOT EXISTS idx_exec_ops_state
                        ON execution_operations(state);

                    CREATE TABLE IF NOT EXISTS execution_events (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        operation_id TEXT,
                        event_type TEXT NOT NULL,
                        from_state TEXT,
                        to_state TEXT,
                        timestamp_ms INTEGER NOT NULL,
                        details_json TEXT NOT NULL,
                        prev_hash TEXT NOT NULL,
                        event_sha256 TEXT NOT NULL
                    );

                    CREATE TRIGGER IF NOT EXISTS trg_execution_events_no_update
                    BEFORE UPDATE ON execution_events
                    BEGIN
                        SELECT RAISE(ABORT, 'execution_events is immutable: UPDATE prohibited');
                    END;

                    CREATE TRIGGER IF NOT EXISTS trg_execution_events_no_delete
                    BEFORE DELETE ON execution_events
                    BEGIN
                        SELECT RAISE(ABORT, 'execution_events is immutable: DELETE prohibited');
                    END;

                    CREATE TABLE IF NOT EXISTS execution_control_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        kill_switch_active INTEGER NOT NULL DEFAULT 0,
                        kill_switch_reason TEXT,
                        kill_switch_triggered_by TEXT,
                        kill_switch_at_ms INTEGER,
                        reconciliation_mismatch INTEGER NOT NULL DEFAULT 0,
                        reconciliation_detail TEXT,
                        updated_at_ms INTEGER NOT NULL
                    );
                    """
                )
                row = conn.execute("SELECT id FROM execution_control_state WHERE id = 1").fetchone()
                if row is None:
                    conn.execute(
                        """
                        INSERT INTO execution_control_state (
                            id, kill_switch_active, kill_switch_reason, kill_switch_triggered_by,
                            kill_switch_at_ms, reconciliation_mismatch, reconciliation_detail, updated_at_ms
                        ) VALUES (1, 0, NULL, NULL, NULL, 0, NULL, ?)
                        """,
                        (_now_ms(),),
                    )
                conn.commit()
            finally:
                conn.close()

    def _append_event(
        self,
        conn: sqlite3.Connection,
        *,
        operation_id: str | None,
        event_type: str,
        from_state: OperationState | None,
        to_state: OperationState | None,
        details: dict[str, Any] | None = None,
    ) -> str:
        last = conn.execute(
            "SELECT event_sha256 FROM execution_events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev_hash = str(last["event_sha256"]) if last else GENESIS_HASH
        ts = _now_ms()
        details_json = _canonical_json(details or {})
        f_val = from_state.value if from_state is not None else None
        t_val = to_state.value if to_state is not None else None
        event_hash = _compute_event_hash(
            prev_hash, operation_id, event_type, f_val, t_val, ts, details_json
        )
        conn.execute(
            """
            INSERT INTO execution_events (
                operation_id, event_type, from_state, to_state,
                timestamp_ms, details_json, prev_hash, event_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (operation_id, event_type, f_val, t_val, ts, details_json, prev_hash, event_hash),
        )
        return event_hash

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> OperationRecord:
        return OperationRecord(
            operation_id=str(row["operation_id"]),
            idempotency_key=str(row["idempotency_key"]),
            payload_sha256=str(row["payload_sha256"]),
            symbol=str(row["symbol"]),
            direction=str(row["direction"]),
            stake=float(row["stake"]),
            timeframe=str(row["timeframe"]),
            decision_id=str(row["decision_id"]),
            state=OperationState(str(row["state"])),
            external_ref=row["external_ref"],
            adapter_name=str(row["adapter_name"]),
            is_simulated=bool(row["is_simulated"]),
            error_code=row["error_code"],
            error_detail=row["error_detail"],
            created_at_ms=int(row["created_at_ms"]),
            updated_at_ms=int(row["updated_at_ms"]),
            settled_at_ms=int(row["settled_at_ms"]) if row["settled_at_ms"] is not None else None,
        )

    def _transition(
        self,
        conn: sqlite3.Connection,
        operation_id: str,
        to_state: OperationState,
        *,
        event_type: str = "STATE_TRANSITION",
        external_ref: str | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> OperationRecord:
        row = conn.execute(
            "SELECT * FROM execution_operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if row is None:
            raise ExecutionEngineError(f"Operação inexistente: {operation_id}")
        from_state = OperationState(str(row["state"]))
        assert_valid_transition(from_state, to_state)
        now = _now_ms()
        settled_at = now if to_state == OperationState.SETTLED else row["settled_at_ms"]
        ext = external_ref if external_ref is not None else row["external_ref"]
        err_c = error_code if error_code is not None else row["error_code"]
        err_d = error_detail if error_detail is not None else row["error_detail"]
        conn.execute(
            """
            UPDATE execution_operations
            SET state = ?, external_ref = ?, error_code = ?, error_detail = ?,
                updated_at_ms = ?, settled_at_ms = ?
            WHERE operation_id = ?
            """,
            (to_state.value, ext, err_c, err_d, now, settled_at, operation_id),
        )
        self._append_event(
            conn,
            operation_id=operation_id,
            event_type=event_type,
            from_state=from_state,
            to_state=to_state,
            details=details or {},
        )
        updated = conn.execute(
            "SELECT * FROM execution_operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        return self._row_to_record(updated)

    def _validate_request(self, request: ExecutionRequest) -> None:
        if not str(request.idempotency_key or "").strip() or len(request.idempotency_key) > 128:
            raise RequestIntegrityError("idempotency_key inválida ou ausente (1..128 chars).")
        if not str(request.symbol or "").strip():
            raise RequestIntegrityError("symbol obrigatório.")
        if request.normalized_direction() not in VALID_DIRECTIONS:
            raise RequestIntegrityError(f"direction inválida: {request.direction!r} (esperado CALL ou PUT).")
        if not (isinstance(request.stake, (int, float)) and request.stake > 0):
            raise RequestIntegrityError("stake deve ser maior que zero.")
        if not (isinstance(request.max_exposure_cap, (int, float)) and request.max_exposure_cap > 0):
            raise RequestIntegrityError("max_exposure_cap deve ser maior que zero.")
        if request.stake > request.max_exposure_cap + 1e-9:
            raise RequestIntegrityError(
                f"Exposição excedida: stake={request.stake} > max_exposure_cap={request.max_exposure_cap}."
            )
        if abs(float(request.martingale_multiplier) - 1.0) > 1e-9:
            raise RequestIntegrityError(
                f"Martingale bloqueado ({MARTINGALE}): multiplicador recebido={request.martingale_multiplier}."
            )
        if str(request.timeframe or "").strip() not in VALID_TIMEFRAMES:
            raise RequestIntegrityError(f"timeframe inválido: {request.timeframe!r}.")
        if not str(request.decision_id or "").strip():
            raise RequestIntegrityError("decision_id obrigatório para rastreabilidade auditável.")
        if not (0 < float(request.timeout_seconds) <= 60.0):
            raise RequestIntegrityError("timeout_seconds fora do intervalo permitido (0..60s).")
        if request.is_experimental_prediction:
            raise RequestIntegrityError(
                "Previsão experimental nunca autoriza execução financeira automaticamente."
            )

    def get_control_state(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM execution_control_state WHERE id = 1").fetchone()
                return {
                    "kill_switch_active": bool(row["kill_switch_active"]),
                    "kill_switch_reason": row["kill_switch_reason"],
                    "kill_switch_triggered_by": row["kill_switch_triggered_by"],
                    "kill_switch_at_ms": row["kill_switch_at_ms"],
                    "reconciliation_mismatch": bool(row["reconciliation_mismatch"]),
                    "reconciliation_detail": row["reconciliation_detail"],
                    "updated_at_ms": int(row["updated_at_ms"]),
                }
            finally:
                conn.close()

    def trigger_kill_switch(self, reason: str, *, triggered_by: str = "operator") -> dict[str, Any]:
        clean_reason = str(reason or "").strip()
        if not clean_reason:
            raise ValueError("Motivo do kill switch é obrigatório.")
        with self._lock:
            conn = self._connect()
            try:
                now = _now_ms()
                conn.execute(
                    """
                    UPDATE execution_control_state
                    SET kill_switch_active = 1,
                        kill_switch_reason = ?,
                        kill_switch_triggered_by = ?,
                        kill_switch_at_ms = ?,
                        updated_at_ms = ?
                    WHERE id = 1
                    """,
                    (clean_reason, str(triggered_by or "operator"), now, now),
                )
                self._append_event(
                    conn,
                    operation_id=None,
                    event_type="KILL_SWITCH_TRIGGERED",
                    from_state=None,
                    to_state=OperationState.BLOCKED_BY_KILL_SWITCH,
                    details={"reason": clean_reason, "triggered_by": triggered_by},
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_control_state()

    def reset_kill_switch(self, operator_note: str, *, reset_by: str = "operator") -> dict[str, Any]:
        note = str(operator_note or "").strip()
        if not note:
            raise ValueError("Nota de auditoria do operador é obrigatória para reset do kill switch.")
        with self._lock:
            conn = self._connect()
            try:
                now = _now_ms()
                conn.execute(
                    """
                    UPDATE execution_control_state
                    SET kill_switch_active = 0,
                        kill_switch_reason = NULL,
                        kill_switch_triggered_by = NULL,
                        kill_switch_at_ms = NULL,
                        reconciliation_mismatch = 0,
                        reconciliation_detail = NULL,
                        updated_at_ms = ?
                    WHERE id = 1
                    """,
                    (now,),
                )
                self._append_event(
                    conn,
                    operation_id=None,
                    event_type="KILL_SWITCH_RESET",
                    from_state=OperationState.BLOCKED_BY_KILL_SWITCH,
                    to_state=None,
                    details={"operator_note": note, "reset_by": reset_by},
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_control_state()

    def get_operation(self, operation_id: str) -> OperationRecord | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM execution_operations WHERE operation_id = ?", (operation_id,)
                ).fetchone()
                return self._row_to_record(row) if row else None
            finally:
                conn.close()

    def list_operations(self, *, limit: int = 100) -> list[OperationRecord]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM execution_operations ORDER BY created_at_ms DESC LIMIT ?",
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
                return [self._row_to_record(r) for r in rows]
            finally:
                conn.close()

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        """Executa o ciclo completo de uma solicitação com idempotência, auditoria e travas."""
        payload_hash = request.payload_sha256()

        with self._lock:
            conn = self._connect()
            try:
                # 1. Verificação rigorosa de idempotência
                existing_row = conn.execute(
                    "SELECT * FROM execution_operations WHERE idempotency_key = ?",
                    (request.idempotency_key,),
                ).fetchone()
                if existing_row is not None:
                    existing = self._row_to_record(existing_row)
                    if existing.payload_sha256 == payload_hash:
                        self._append_event(
                            conn,
                            operation_id=existing.operation_id,
                            event_type="IDEMPOTENCY_REPLAY",
                            from_state=existing.state,
                            to_state=existing.state,
                            details={"idempotency_key": request.idempotency_key},
                        )
                        conn.commit()
                        return ExecutionResult(
                            operation=existing,
                            replayed=True,
                            blocked=(existing.state in {OperationState.BLOCKED_BY_KILL_SWITCH, OperationState.BLOCKED_BY_POLICY}),
                            message="Solicitação idempotente retornada sem duplicidade.",
                        )
                    self._append_event(
                        conn,
                        operation_id=existing.operation_id,
                        event_type="IDEMPOTENCY_CONFLICT",
                        from_state=existing.state,
                        to_state=existing.state,
                        details={
                            "idempotency_key": request.idempotency_key,
                            "existing_sha256": existing.payload_sha256,
                            "incoming_sha256": payload_hash,
                        },
                    )
                    conn.commit()
                    raise IdempotencyConflictError(
                        f"Conflito de idempotência para chave {request.idempotency_key!r}: payload divergente."
                    )

                operation_id = f"op_{uuid.uuid4().hex}"
                now = _now_ms()
                conn.execute(
                    """
                    INSERT INTO execution_operations (
                        operation_id, idempotency_key, payload_sha256, symbol, direction,
                        stake, timeframe, decision_id, state, external_ref, adapter_name,
                        is_simulated, error_code, error_detail, created_at_ms, updated_at_ms, settled_at_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, NULL, ?, ?, NULL)
                    """,
                    (
                        operation_id,
                        request.idempotency_key,
                        payload_hash,
                        str(request.symbol or "").strip().upper(),
                        request.normalized_direction(),
                        float(request.stake),
                        str(request.timeframe or "").strip(),
                        str(request.decision_id or "").strip(),
                        OperationState.CREATED.value,
                        self.adapter.adapter_name,
                        1 if self.adapter.is_simulated else 0,
                        now,
                        now,
                    ),
                )
                self._append_event(
                    conn,
                    operation_id=operation_id,
                    event_type="OPERATION_CREATED",
                    from_state=None,
                    to_state=OperationState.CREATED,
                    details={
                        "idempotency_key": request.idempotency_key,
                        "payload_sha256": payload_hash,
                        "mode": self.mode.value,
                        "simulated": self.adapter.is_simulated,
                    },
                )

                # 2. Verificar Kill Switch / Bloqueio por inconsistência
                ctrl = conn.execute("SELECT * FROM execution_control_state WHERE id = 1").fetchone()
                if bool(ctrl["kill_switch_active"]) or bool(ctrl["reconciliation_mismatch"]):
                    reason = ctrl["kill_switch_reason"] or ctrl["reconciliation_detail"] or "KILL_SWITCH_ACTIVE"
                    rec = self._transition(
                        conn,
                        operation_id,
                        OperationState.BLOCKED_BY_KILL_SWITCH,
                        event_type="BLOCKED_BY_KILL_SWITCH",
                        error_code="KILL_SWITCH_ACTIVE",
                        error_detail=str(reason),
                        details={"reason": str(reason)},
                    )
                    conn.commit()
                    return ExecutionResult(
                        operation=rec,
                        replayed=False,
                        blocked=True,
                        message=f"Operação bloqueada pelo kill switch global: {reason}",
                    )

                # 3. Validar integridade da solicitação e limites de risco
                try:
                    self._validate_request(request)
                except RequestIntegrityError as exc:
                    self._transition(
                        conn,
                        operation_id,
                        OperationState.REJECTED,
                        event_type="VALIDATION_FAILED",
                        error_code="REQUEST_INTEGRITY_ERROR",
                        error_detail=str(exc),
                        details={"reason": str(exc)},
                    )
                    conn.commit()
                    raise

                # 4. Verificar política de produção (REAL_ORDERS=0 / LIVE_EXECUTION=DISABLED)
                if self.mode == ExecutionMode.BLOCKED_PRODUCTION or not self.adapter.is_simulated:
                    self._transition(
                        conn,
                        operation_id,
                        OperationState.BLOCKED_BY_POLICY,
                        event_type="BLOCKED_BY_PRODUCTION_POLICY",
                        error_code="LIVE_EXECUTION_DISABLED",
                        error_detail="REAL_ORDERS=0; LIVE_EXECUTION=DISABLED; DECISION=AGUARDAR",
                        details={"locks": PERMANENT_EXECUTION_LOCKS},
                    )
                    conn.commit()
                    # Aciona também o adaptador bloqueado para garantia em defesa em profundidade
                    self.adapter.submit(operation_id, request)
                    raise LiveExecutionBlockedError("REAL_ORDERS=0; LIVE_EXECUTION=DISABLED")

                # 5. Transição CREATED -> VALIDATED -> SUBMITTED (persistida antes do envio externo)
                self._transition(
                    conn,
                    operation_id,
                    OperationState.VALIDATED,
                    event_type="REQUEST_VALIDATED",
                    details={"max_exposure_cap": request.max_exposure_cap, "martingale": MARTINGALE},
                )
                self._transition(
                    conn,
                    operation_id,
                    OperationState.SUBMITTED,
                    event_type="ADAPTER_SUBMIT_START",
                    details={"adapter": self.adapter.adapter_name, "timeout_seconds": request.timeout_seconds},
                )
                conn.commit()
            finally:
                conn.close()

            # 6. Submissão ao adaptador (ainda sob lock de instância para consistência de concorrência)
            conn = self._connect()
            try:
                try:
                    resp = self.adapter.submit(operation_id, request)
                except (AdapterTimeoutError, TimeoutError) as exc:
                    rec = self._transition(
                        conn,
                        operation_id,
                        OperationState.TIMED_OUT,
                        event_type="ADAPTER_TIMEOUT",
                        error_code="ADAPTER_TIMEOUT",
                        error_detail=str(exc),
                        details={"error": str(exc)},
                    )
                    conn.commit()
                    return ExecutionResult(operation=rec, replayed=False, blocked=False, message=str(exc))
                except (AdapterCommunicationError, ConnectionError, OSError) as exc:
                    rec = self._transition(
                        conn,
                        operation_id,
                        OperationState.FAILED,
                        event_type="ADAPTER_COMMUNICATION_FAILURE",
                        error_code="COMMUNICATION_FAILURE",
                        error_detail=str(exc),
                        details={"error": str(exc)},
                    )
                    conn.commit()
                    return ExecutionResult(operation=rec, replayed=False, blocked=False, message=str(exc))

                # 7. Validação da integridade da resposta do adaptador
                if (
                    not isinstance(resp, AdapterSubmitResult)
                    or not resp.raw_valid
                    or resp.status not in {"ACKNOWLEDGED", "SETTLED", "REJECTED"}
                    or (resp.status in {"ACKNOWLEDGED", "SETTLED"} and not str(resp.external_ref or "").strip())
                ):
                    detail = f"Resposta inválida do adaptador: {resp!r}"
                    rec = self._transition(
                        conn,
                        operation_id,
                        OperationState.FAILED,
                        event_type="ADAPTER_RESPONSE_INVALID",
                        error_code="INVALID_ADAPTER_RESPONSE",
                        error_detail=detail,
                        details={"raw_status": getattr(resp, "status", None)},
                    )
                    conn.commit()
                    return ExecutionResult(operation=rec, replayed=False, blocked=False, message=detail)

                if resp.status == "REJECTED":
                    rec = self._transition(
                        conn,
                        operation_id,
                        OperationState.REJECTED,
                        event_type="ADAPTER_REJECTED",
                        external_ref=resp.external_ref,
                        error_code="ADAPTER_REJECTED",
                        error_detail=resp.detail,
                        details={"detail": resp.detail},
                    )
                elif resp.status == "ACKNOWLEDGED":
                    rec = self._transition(
                        conn,
                        operation_id,
                        OperationState.ACKNOWLEDGED,
                        event_type="ADAPTER_ACKNOWLEDGED",
                        external_ref=resp.external_ref,
                        details={"detail": resp.detail},
                    )
                else:  # SETTLED
                    self._transition(
                        conn,
                        operation_id,
                        OperationState.ACKNOWLEDGED,
                        event_type="ADAPTER_ACKNOWLEDGED",
                        external_ref=resp.external_ref,
                        details={"detail": resp.detail},
                    )
                    rec = self._transition(
                        conn,
                        operation_id,
                        OperationState.SETTLED,
                        event_type="OPERATION_SETTLED",
                        external_ref=resp.external_ref,
                        details={"detail": resp.detail},
                    )

                conn.commit()
                return ExecutionResult(
                    operation=rec,
                    replayed=False,
                    blocked=False,
                    message=f"Operação concluída em modo simulado: {rec.state.value}",
                )
            finally:
                conn.close()

    def reconcile_operation(self, operation_id: str) -> ReconciliationResult:
        """Reconcilia o estado local de uma operação contra o adaptador; bloqueia automaticamente se divergir."""
        with self._lock:
            op = self.get_operation(operation_id)
            if op is None:
                raise ExecutionEngineError(f"Operação não encontrada para reconciliação: {operation_id}")

            ext = self.adapter.query_status(op.operation_id, op.external_ref)
            ext_status = str(ext.status) if isinstance(ext, AdapterStatusResult) else "INVALID"

            conn = self._connect()
            try:
                # Resposta malformada na reconciliação -> inconsistência + kill switch
                if not isinstance(ext, AdapterStatusResult) or not ext.raw_valid:
                    return self._trigger_reconciliation_lock(
                        conn, op, ext_status, "Resposta inválida durante reconciliação."
                    )

                # Casos consistentes
                if op.state == OperationState.SETTLED and ext_status == "SETTLED":
                    self._append_event(
                        conn,
                        operation_id=op.operation_id,
                        event_type="RECONCILIATION_MATCHED",
                        from_state=op.state,
                        to_state=op.state,
                        details={"external_status": ext_status},
                    )
                    conn.commit()
                    return ReconciliationResult(
                        operation_id=op.operation_id,
                        matched=True,
                        previous_state=op.state,
                        new_state=op.state,
                        external_status=ext_status,
                        detail="Estado SETTLED reconciliado com sucesso.",
                    )

                if op.state in {OperationState.SUBMITTED, OperationState.ACKNOWLEDGED}:
                    if ext_status == "SETTLED":
                        if op.state == OperationState.SUBMITTED:
                            self._transition(
                                conn,
                                op.operation_id,
                                OperationState.ACKNOWLEDGED,
                                event_type="RECONCILIATION_ADVANCE_ACK",
                                external_ref=ext.external_ref,
                                details={"external_status": ext_status},
                            )
                        rec = self._transition(
                            conn,
                            op.operation_id,
                            OperationState.SETTLED,
                            event_type="RECONCILIATION_SETTLED",
                            external_ref=ext.external_ref,
                            details={"external_status": ext_status},
                        )
                        conn.commit()
                        return ReconciliationResult(
                            operation_id=op.operation_id,
                            matched=True,
                            previous_state=op.state,
                            new_state=rec.state,
                            external_status=ext_status,
                            detail="Operação em voo reconciliada para SETTLED.",
                        )
                    if ext_status == "ACKNOWLEDGED":
                        new_state = op.state
                        if op.state == OperationState.SUBMITTED:
                            rec = self._transition(
                                conn,
                                op.operation_id,
                                OperationState.ACKNOWLEDGED,
                                event_type="RECONCILIATION_ADVANCE_ACK",
                                external_ref=ext.external_ref,
                                details={"external_status": ext_status},
                            )
                            new_state = rec.state
                        else:
                            self._append_event(
                                conn,
                                operation_id=op.operation_id,
                                event_type="RECONCILIATION_MATCHED",
                                from_state=op.state,
                                to_state=op.state,
                                details={"external_status": ext_status},
                            )
                        conn.commit()
                        return ReconciliationResult(
                            operation_id=op.operation_id,
                            matched=True,
                            previous_state=op.state,
                            new_state=new_state,
                            external_status=ext_status,
                            detail="Operação em voo reconciliada como ACKNOWLEDGED.",
                        )
                    if ext_status == "REJECTED":
                        rec = self._transition(
                            conn,
                            op.operation_id,
                            OperationState.REJECTED,
                            event_type="RECONCILIATION_REJECTED",
                            external_ref=ext.external_ref,
                            error_code="EXTERNAL_REJECTED",
                            error_detail=ext.detail,
                            details={"external_status": ext_status},
                        )
                        conn.commit()
                        return ReconciliationResult(
                            operation_id=op.operation_id,
                            matched=True,
                            previous_state=op.state,
                            new_state=rec.state,
                            external_status=ext_status,
                            detail="Operação em voo reconciliada como REJECTED.",
                        )

                if op.state == OperationState.REJECTED and ext_status == "REJECTED":
                    self._append_event(
                        conn,
                        operation_id=op.operation_id,
                        event_type="RECONCILIATION_MATCHED",
                        from_state=op.state,
                        to_state=op.state,
                        details={"external_status": ext_status},
                    )
                    conn.commit()
                    return ReconciliationResult(
                        operation_id=op.operation_id,
                        matched=True,
                        previous_state=op.state,
                        new_state=op.state,
                        external_status=ext_status,
                        detail="Estado REJECTED reconciliado.",
                    )

                # Qualquer divergência aciona bloqueio automático por inconsistência
                return self._trigger_reconciliation_lock(
                    conn,
                    op,
                    ext_status,
                    f"Divergência de reconciliação: local={op.state.value} vs externo={ext_status}.",
                )
            finally:
                conn.close()

    def _trigger_reconciliation_lock(
        self,
        conn: sqlite3.Connection,
        op: OperationRecord,
        ext_status: str,
        detail: str,
    ) -> ReconciliationResult:
        new_state = op.state
        if op.state in IN_FLIGHT_STATES:
            rec = self._transition(
                conn,
                op.operation_id,
                OperationState.RECONCILIATION_MISMATCH,
                event_type="RECONCILIATION_MISMATCH",
                error_code="RECONCILIATION_MISMATCH",
                error_detail=detail,
                details={"local_state": op.state.value, "external_status": ext_status},
            )
            new_state = rec.state
        else:
            self._append_event(
                conn,
                operation_id=op.operation_id,
                event_type="RECONCILIATION_MISMATCH",
                from_state=op.state,
                to_state=op.state,
                details={"local_state": op.state.value, "external_status": ext_status, "detail": detail},
            )

        now = _now_ms()
        conn.execute(
            """
            UPDATE execution_control_state
            SET kill_switch_active = 1,
                kill_switch_reason = ?,
                kill_switch_triggered_by = 'automatic_reconciliation_guard',
                kill_switch_at_ms = ?,
                reconciliation_mismatch = 1,
                reconciliation_detail = ?,
                updated_at_ms = ?
            WHERE id = 1
            """,
            (f"AUTOMATIC_RECONCILIATION_MISMATCH: {detail}", now, detail, now),
        )
        self._append_event(
            conn,
            operation_id=op.operation_id,
            event_type="AUTOMATIC_KILL_SWITCH_ON_MISMATCH",
            from_state=new_state,
            to_state=OperationState.BLOCKED_BY_KILL_SWITCH,
            details={"detail": detail},
        )
        conn.commit()
        return ReconciliationResult(
            operation_id=op.operation_id,
            matched=False,
            previous_state=op.state,
            new_state=new_state,
            external_status=ext_status,
            kill_switch_triggered=True,
            detail=detail,
        )

    def recover_in_flight_operations(self) -> list[ReconciliationResult]:
        """Recupera operações em voo após reinicialização do processo."""
        results: list[ReconciliationResult] = []
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM execution_operations
                    WHERE state IN ('CREATED', 'VALIDATED', 'SUBMITTED', 'ACKNOWLEDGED')
                    ORDER BY created_at_ms ASC
                    """
                ).fetchall()
                in_flight = [self._row_to_record(r) for r in rows]
            finally:
                conn.close()

            for op in in_flight:
                if op.state in {OperationState.CREATED, OperationState.VALIDATED}:
                    conn = self._connect()
                    try:
                        rec = self._transition(
                            conn,
                            op.operation_id,
                            OperationState.FAILED,
                            event_type="RESTART_RECOVERY_PRE_SUBMIT",
                            error_code="CRASH_BEFORE_SUBMIT_RECOVERED",
                            error_detail="Processo reiniciado antes da submissão ao adaptador.",
                            details={"previous_state": op.state.value},
                        )
                        conn.commit()
                        results.append(
                            ReconciliationResult(
                                operation_id=op.operation_id,
                                matched=True,
                                previous_state=op.state,
                                new_state=rec.state,
                                external_status="NOT_SUBMITTED",
                                detail="Operação pré-submissão finalizada com segurança após restart.",
                            )
                        )
                    finally:
                        conn.close()
                else:
                    results.append(self.reconcile_operation(op.operation_id))
        return results

    def verify_event_chain_integrity(self) -> dict[str, Any]:
        """Verifica toda a cadeia SHA-256 do log imutável execution_events."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM execution_events ORDER BY seq ASC").fetchall()
                expected_prev = GENESIS_HASH
                for row in rows:
                    if str(row["prev_hash"]) != expected_prev:
                        return {
                            "valid": False,
                            "total_events": len(rows),
                            "broken_at_seq": int(row["seq"]),
                            "reason": "prev_hash_mismatch",
                        }
                    recomputed = _compute_event_hash(
                        str(row["prev_hash"]),
                        row["operation_id"],
                        str(row["event_type"]),
                        row["from_state"],
                        row["to_state"],
                        int(row["timestamp_ms"]),
                        str(row["details_json"]),
                    )
                    if recomputed != str(row["event_sha256"]):
                        return {
                            "valid": False,
                            "total_events": len(rows),
                            "broken_at_seq": int(row["seq"]),
                            "reason": "event_sha256_mismatch",
                        }
                    expected_prev = recomputed
                return {
                    "valid": True,
                    "total_events": len(rows),
                    "head_sha256": expected_prev,
                }
            finally:
                conn.close()

    def export_backup(self, dest_path: Path | str) -> dict[str, Any]:
        """Cria backup consistente via SQLite online backup API com SHA-256 e integrity_check."""
        dst = Path(dest_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            src_conn = sqlite3.connect(str(self.db_path), timeout=10.0)
            dst_conn = sqlite3.connect(str(dst))
            try:
                src_conn.backup(dst_conn)
                chk = dst_conn.execute("PRAGMA integrity_check").fetchone()
                integrity = str(chk[0]) if chk else "no_result"
                if integrity != "ok":
                    raise sqlite3.DatabaseError(f"Backup gerado falhou integrity_check: {integrity}")
            finally:
                dst_conn.close()
                src_conn.close()

            digest = hashlib.sha256()
            with dst.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
            return {
                "ok": True,
                "path": str(dst),
                "size_bytes": dst.stat().st_size,
                "sha256": digest.hexdigest(),
                "integrity": "ok",
            }

    def restore_backup(self, backup_path: Path | str) -> dict[str, Any]:
        """Restaura backup validado em modo seguro; rejeita backups corrompidos antes de sobrescrever."""
        src = Path(backup_path)
        if not src.exists() or not src.is_file():
            raise FileNotFoundError(f"Backup não encontrado: {src}")

        with self._lock:
            # 1. Validar backup antes de tocar no banco atual
            src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
            try:
                chk = src_conn.execute("PRAGMA integrity_check").fetchone()
                if not chk or str(chk[0]) != "ok":
                    raise sqlite3.DatabaseError(f"Backup corrompido rejeitado: {chk}")
                tables = {
                    str(r[0])
                    for r in src_conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                required = {"execution_operations", "execution_events", "execution_control_state"}
                if not required.issubset(tables):
                    raise sqlite3.DatabaseError(
                        f"Backup sem tabelas obrigatórias do motor de execução: {sorted(required - tables)}"
                    )
            finally:
                src_conn.close()

            # 2. Copiar para arquivo temporário e substituir atomicamente
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{self.db_path.name}.restore-", suffix=".sqlite3", dir=str(self.db_path.parent)
            )
            os.close(fd)
            tmp_path = Path(tmp_name)
            try:
                s_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
                d_conn = sqlite3.connect(str(tmp_path))
                try:
                    s_conn.backup(d_conn)
                    d_conn.execute("PRAGMA journal_mode=WAL")
                    d_chk = d_conn.execute("PRAGMA integrity_check").fetchone()
                    if not d_chk or str(d_chk[0]) != "ok":
                        raise sqlite3.DatabaseError(f"Falha na validação pós-cópia: {d_chk}")
                finally:
                    d_conn.close()
                    s_conn.close()

                for suffix in ("-wal", "-shm"):
                    sidecar = Path(f"{self.db_path}{suffix}")
                    if sidecar.exists():
                        sidecar.unlink()
                os.replace(tmp_path, self.db_path)
            finally:
                tmp_path.unlink(missing_ok=True)

            chain = self.verify_event_chain_integrity()
            if not chain["valid"]:
                raise sqlite3.DatabaseError(f"Cadeia de auditoria inválida no backup restaurado: {chain}")
            return {
                "ok": True,
                "restored_path": str(self.db_path),
                "event_chain": chain,
            }

    def get_operational_status(self) -> dict[str, Any]:
        """Snapshot somente leitura do estado operacional para API e interface."""
        with self._lock:
            ctrl = self.get_control_state()
            chain = self.verify_event_chain_integrity()
            conn = self._connect()
            try:
                total_ops = int(
                    conn.execute("SELECT COUNT(*) FROM execution_operations").fetchone()[0]
                )
                in_flight = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM execution_operations "
                        "WHERE state IN ('CREATED', 'VALIDATED', 'SUBMITTED', 'ACKNOWLEDGED')"
                    ).fetchone()[0]
                )
                journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0])
            finally:
                conn.close()

            execution_blocked = (
                self.mode == ExecutionMode.BLOCKED_PRODUCTION
                or REAL_ORDERS == 0
                or LIVE_EXECUTION == "DISABLED"
                or ctrl["kill_switch_active"]
                or ctrl["reconciliation_mismatch"]
            )

            return {
                "system_available": True,
                "execution_blocked": bool(execution_blocked),
                "homologation_ready": True,
                "homologation_status": "VALIDATED_ISOLATED_SIMULATOR",
                "mode": self.mode.value,
                "simulated_operation_only": True,
                "broker_connected": False,
                "adapter_name": self.adapter.adapter_name,
                "kill_switch_active": bool(ctrl["kill_switch_active"]),
                "kill_switch_reason": ctrl["kill_switch_reason"],
                "reconciliation_mismatch": bool(ctrl["reconciliation_mismatch"]),
                "reconciliation_detail": ctrl["reconciliation_detail"],
                "security_status": "HARDENED_LOCKED" if chain["valid"] else "AUDIT_CHAIN_ALERT",
                "sqlite_journal_mode": journal_mode,
                "total_operations": total_ops,
                "in_flight_count": in_flight,
                "event_chain_valid": bool(chain["valid"]),
                "total_audit_events": int(chain["total_events"]),
                "permanent_locks": dict(PERMANENT_EXECUTION_LOCKS),
            }
