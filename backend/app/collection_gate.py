"""Gate central fail-closed de autorização de coleta externa e proveniência.

Toda operação externa de mercado (HTTP, HTTPS, REST, WebSocket, backfill,
polling, descoberta, metadados, fallbacks) passa por este módulo no momento
da operação, com controle de época, barreira de revogação, concorrência e
rastreabilidade auditável.

Padrão fail-closed: configuração ausente, inválida, ambígua ou contraditória
resulta em NEGADO.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

from .front_aa_evidence_governance import FRONT_AA_LOCK_STATE
from .prospective_observation import LIVE_COLLECTION_ENABLED
from .research_reopening_gate import LIVE_BROKER_CONNECTION_ENABLED

XGLOBAL_DEPENDENCY_ENABLED: bool = bool(FRONT_AA_LOCK_STATE.get("XGLOBAL_DEPENDENCY_ENABLED", False))

log = logging.getLogger("titan.collection_gate")

# Hosts de mercado conhecidos — nunca permitidos sob EXTERNAL_AUXILIARY
MARKET_DATA_HOSTS: frozenset[str] = frozenset({
    "symbol-prices-aggregator.mybrokerdev.com",
    "symbol-ws.mybrokerdev.com",
    "api.kraken.com",
    "api.exchange.coinbase.com",
    "data.binance.vision",
    "api.binance.com",
    "datafeed.dukascopy.com",
    "www.histdata.com",
    "www.truefx.com",
    "www.okx.com",
    "public.bybit.com",
})

XGLOBAL_HOSTS: frozenset[str] = frozenset({
    "symbol-prices-aggregator.mybrokerdev.com",
    "symbol-ws.mybrokerdev.com",
})

VALID_BOOL_FALSE: frozenset[str] = frozenset({"0", "false", "off", "no"})
VALID_BOOL_TRUE: frozenset[str] = frozenset({"1", "true", "on", "yes"})


class SourceCategory(str, Enum):
    MARKET_DATA = "MARKET_DATA"
    EXTERNAL_AUXILIARY = "EXTERNAL_AUXILIARY"
    PERSISTENCE_EXTERNAL = "PERSISTENCE_EXTERNAL"
    SELF_HEALTHCHECK = "SELF_HEALTHCHECK"


class IngestionType(str, Enum):
    TITAN_COLLECTION = "TITAN_COLLECTION"
    EXTERNAL_RECEIPT = "EXTERNAL_RECEIPT"
    STORED_READ = "STORED_READ"
    INTERNAL_REPROCESS = "INTERNAL_REPROCESS"


class CollectionBlockedError(PermissionError):
    """Levantada quando o gate recusa uma operação de coleta ou rede."""

    def __init__(self, decision: "GateDecision") -> None:
        self.decision = decision
        super().__init__(
            f"COLLECTION_BLOCKED[{decision.category.value}] "
            f"source={decision.source} op={decision.operation} "
            f"reason={decision.reason} auth_id={decision.authorization_id}"
        )


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    authorization_id: str
    epoch: int
    category: SourceCategory
    source: str
    operation: str
    caller: str
    reason: str
    timestamp_ms: int
    url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "authorization_id": self.authorization_id,
            "epoch": self.epoch,
            "category": self.category.value,
            "source": self.source,
            "operation": self.operation,
            "caller": self.caller,
            "reason": self.reason,
            "timestamp_ms": self.timestamp_ms,
            "url": self.url,
        }


@dataclass(frozen=True)
class RevocationResult:
    ok: bool
    previous_epoch: int
    new_epoch: int
    cancelled_tasks: int
    closed_clients: int
    residual_tasks: tuple[str, ...]
    residual_clients: int
    stop_condition: bool
    reason: str


def _parse_strict_bool_env(name: str) -> tuple[bool | None, bool]:
    """Lê flag booleana estrita. Retorna (valor_ou_None_se_ausente, valido)."""
    raw = os.environ.get(name)
    if raw is None:
        return None, True
    val = raw.strip().lower()
    if val == "":
        return None, False
    if val in VALID_BOOL_FALSE:
        return False, True
    if val in VALID_BOOL_TRUE:
        return True, True
    return None, False


def _host_of(url: str) -> str:
    if not url:
        return ""
    try:
        return (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return ""


def _is_xglobal_target(source: str, url: str) -> bool:
    host = _host_of(url)
    if host in XGLOBAL_HOSTS or "mybrokerdev.com" in host or "xglobal" in host:
        return True
    s = (source or "").strip().lower()
    return "xglobal" in s or "mybroker" in s


def _is_market_host(url: str) -> bool:
    host = _host_of(url)
    if not host:
        return False
    return host in MARKET_DATA_HOSTS or host.endswith(".mybrokerdev.com")


CLIENT_ACTIVE = "ACTIVE"
CLIENT_CLOSING = "CLOSING"
CLIENT_CLOSED = "CLOSED"
CLIENT_FAILED = "FAILED"


class CollectionGate:
    """Ponto único de autorização fail-closed, controle de época e barreira de revogação."""

    def __init__(self, *, audit_maxlen: int = 2000) -> None:
        self._lock = threading.RLock()
        self._epoch: int = 1
        self._audit: deque[GateDecision] = deque(maxlen=audit_maxlen)
        self._bridge_audit: deque[dict[str, Any]] = deque(maxlen=audit_maxlen)
        self._tasks: dict[str, tuple[asyncio.Task[Any], int, SourceCategory]] = {}
        # Registro de clientes: (cliente, época, categoria, estado). Estados: ACTIVE, CLOSING, CLOSED, FAILED.
        # Um cliente só sai do registro depois de fechamento CONFIRMADO.
        self._clients: list[list[Any]] = []
        self._revoke_lock: asyncio.Lock | None = None
        self._revoke_lock_loop: Any = None
        self._revocation_in_progress = False
        self._revocation_events: list[asyncio.Event] = []
        # Autorizações temporárias somente para testes isolados (nunca ativas por padrão)
        self._test_authorizations: dict[SourceCategory, tuple[int, set[str] | None]] = {}

    @property
    def epoch(self) -> int:
        with self._lock:
            return self._epoch

    def is_epoch_valid(self, epoch: int) -> bool:
        with self._lock:
            return int(epoch) == self._epoch

    def audit_log(self) -> list[dict[str, Any]]:
        with self._lock:
            return [d.to_dict() for d in self._audit]

    def bridge_audit_log(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._bridge_audit)

    def clear_audit_for_tests(self) -> None:
        with self._lock:
            self._audit.clear()
            self._bridge_audit.clear()

    def _record(self, decision: GateDecision) -> GateDecision:
        with self._lock:
            self._audit.append(decision)
        level = logging.INFO if decision.allowed else logging.WARNING
        log.log(
            level,
            "titan_gate allowed=%s auth_id=%s epoch=%s category=%s source=%s op=%s caller=%s reason=%s",
            decision.allowed,
            decision.authorization_id,
            decision.epoch,
            decision.category.value,
            decision.source,
            decision.operation,
            decision.caller,
            decision.reason,
        )
        return decision

    def grant_for_isolated_test(
        self,
        category: SourceCategory,
        *,
        sources: set[str] | None = None,
    ) -> int:
        """Autorização temporária explícita apenas para testes isolados (revogável)."""
        with self._lock:
            self._test_authorizations[category] = (self._epoch, set(sources) if sources is not None else None)
            return self._epoch

    def authorize(
        self,
        category: SourceCategory | str,
        source: str,
        operation: str,
        caller: str,
        *,
        epoch: int | None = None,
        url: str = "",
    ) -> GateDecision:
        now_ms = int(time.time() * 1000)
        auth_id = f"gate-{uuid.uuid4().hex[:16]}"

        if not isinstance(category, SourceCategory):
            try:
                category = SourceCategory(str(category))
            except ValueError:
                return self._record(
                    GateDecision(
                        allowed=False,
                        authorization_id=auth_id,
                        epoch=self.epoch,
                        category=SourceCategory.MARKET_DATA,
                        source=str(source),
                        operation=str(operation),
                        caller=str(caller),
                        reason="INVALID_CATEGORY",
                        timestamp_ms=now_ms,
                        url=str(url),
                    )
                )

        with self._lock:
            cur_epoch = self._epoch
            if epoch is not None and int(epoch) != cur_epoch:
                return self._record(
                    GateDecision(
                        allowed=False,
                        authorization_id=auth_id,
                        epoch=cur_epoch,
                        category=category,
                        source=source,
                        operation=operation,
                        caller=caller,
                        reason="STALE_EPOCH",
                        timestamp_ms=now_ms,
                        url=url,
                    )
                )

            # Validar configuração estrita fail-closed
            gate_mode_raw = os.environ.get("TITAN_COLLECTION_GATE_MODE")
            if gate_mode_raw is not None:
                gm = gate_mode_raw.strip().lower()
                if gm not in {"strict", "closed"}:
                    return self._record(
                        GateDecision(
                            allowed=False,
                            authorization_id=auth_id,
                            epoch=cur_epoch,
                            category=category,
                            source=source,
                            operation=operation,
                            caller=caller,
                            reason="INVALID_GATE_MODE_CONFIG",
                            timestamp_ms=now_ms,
                            url=url,
                        )
                    )

            live_env, live_valid = _parse_strict_bool_env("TITAN_LIVE_COLLECTION_ENABLED")
            xglobal_env, xglobal_valid = _parse_strict_bool_env("TITAN_XGLOBAL_DEPENDENCY_ENABLED")
            if not live_valid or not xglobal_valid:
                return self._record(
                    GateDecision(
                        allowed=False,
                        authorization_id=auth_id,
                        epoch=cur_epoch,
                        category=category,
                        source=source,
                        operation=operation,
                        caller=caller,
                        reason="AMBIGUOUS_OR_INVALID_ENV_CONFIG",
                        timestamp_ms=now_ms,
                        url=url,
                    )
                )

            # Autorização explícita de teste isolado (vinculada à época corrente)
            test_grant = self._test_authorizations.get(category)
            test_granted = False
            if test_grant is not None:
                grant_epoch, allowed_sources = test_grant
                if grant_epoch == cur_epoch and (allowed_sources is None or source in allowed_sources):
                    test_granted = True

            if category == SourceCategory.MARKET_DATA:
                if _is_xglobal_target(source, url) and not (XGLOBAL_DEPENDENCY_ENABLED and xglobal_env is True):
                    if not test_granted:
                        return self._record(
                            GateDecision(
                                allowed=False,
                                authorization_id=auth_id,
                                epoch=cur_epoch,
                                category=category,
                                source=source,
                                operation=operation,
                                caller=caller,
                                reason="XGLOBAL_DEPENDENCY_DISABLED",
                                timestamp_ms=now_ms,
                                url=url,
                            )
                        )
                if not (LIVE_COLLECTION_ENABLED and live_env is True) and not test_granted:
                    reason = "BRIDGE_INGEST_BLOCKED" if source == "bridge_post_candles" else "LIVE_COLLECTION_DISABLED"
                    return self._record(
                        GateDecision(
                            allowed=False,
                            authorization_id=auth_id,
                            epoch=cur_epoch,
                            category=category,
                            source=source,
                            operation=operation,
                            caller=caller,
                            reason=reason,
                            timestamp_ms=now_ms,
                            url=url,
                        )
                    )
                return self._record(
                    GateDecision(
                        allowed=True,
                        authorization_id=auth_id,
                        epoch=cur_epoch,
                        category=category,
                        source=source,
                        operation=operation,
                        caller=caller,
                        reason="EXPLICIT_TEST_GRANT" if test_granted else "EXPLICIT_AUTHORIZED",
                        timestamp_ms=now_ms,
                        url=url,
                    )
                )

            if category == SourceCategory.EXTERNAL_AUXILIARY:
                # Nunca permitir host de mercado pela categoria auxiliar
                if _is_market_host(url) or _is_xglobal_target(source, url):
                    return self._record(
                        GateDecision(
                            allowed=False,
                            authorization_id=auth_id,
                            epoch=cur_epoch,
                            category=category,
                            source=source,
                            operation=operation,
                            caller=caller,
                            reason="AUXILIARY_CANNOT_ACCESS_MARKET_HOST",
                            timestamp_ms=now_ms,
                            url=url,
                        )
                    )
                aux_env, aux_valid = _parse_strict_bool_env("TITAN_EXTERNAL_AUXILIARY_ENABLED")
                if not aux_valid:
                    return self._record(
                        GateDecision(
                            allowed=False,
                            authorization_id=auth_id,
                            epoch=cur_epoch,
                            category=category,
                            source=source,
                            operation=operation,
                            caller=caller,
                            reason="INVALID_AUXILIARY_CONFIG",
                            timestamp_ms=now_ms,
                            url=url,
                        )
                    )
                if aux_env is True or test_granted:
                    return self._record(
                        GateDecision(
                            allowed=True,
                            authorization_id=auth_id,
                            epoch=cur_epoch,
                            category=category,
                            source=source,
                            operation=operation,
                            caller=caller,
                            reason="AUXILIARY_AUTHORIZED",
                            timestamp_ms=now_ms,
                            url=url,
                        )
                    )
                return self._record(
                    GateDecision(
                        allowed=False,
                        authorization_id=auth_id,
                        epoch=cur_epoch,
                        category=category,
                        source=source,
                        operation=operation,
                        caller=caller,
                        reason="EXTERNAL_AUXILIARY_DISABLED",
                        timestamp_ms=now_ms,
                        url=url,
                    )
                )

            if category == SourceCategory.PERSISTENCE_EXTERNAL:
                if _is_market_host(url) or _is_xglobal_target(source, url):
                    return self._record(
                        GateDecision(
                            allowed=False,
                            authorization_id=auth_id,
                            epoch=cur_epoch,
                            category=category,
                            source=source,
                            operation=operation,
                            caller=caller,
                            reason="PERSISTENCE_CANNOT_ACCESS_MARKET_HOST",
                            timestamp_ms=now_ms,
                            url=url,
                        )
                    )
                pers_env, pers_valid = _parse_strict_bool_env("TITAN_PERSISTENCE_EXTERNAL_ENABLED")
                if not pers_valid:
                    return self._record(
                        GateDecision(
                            allowed=False,
                            authorization_id=auth_id,
                            epoch=cur_epoch,
                            category=category,
                            source=source,
                            operation=operation,
                            caller=caller,
                            reason="INVALID_PERSISTENCE_CONFIG",
                            timestamp_ms=now_ms,
                            url=url,
                        )
                    )
                if pers_env is True or test_granted:
                    return self._record(
                        GateDecision(
                            allowed=True,
                            authorization_id=auth_id,
                            epoch=cur_epoch,
                            category=category,
                            source=source,
                            operation=operation,
                            caller=caller,
                            reason="PERSISTENCE_AUTHORIZED",
                            timestamp_ms=now_ms,
                            url=url,
                        )
                    )
                return self._record(
                    GateDecision(
                        allowed=False,
                        authorization_id=auth_id,
                        epoch=cur_epoch,
                        category=category,
                        source=source,
                        operation=operation,
                        caller=caller,
                        reason="PERSISTENCE_EXTERNAL_DISABLED",
                        timestamp_ms=now_ms,
                        url=url,
                    )
                )

            if category == SourceCategory.SELF_HEALTHCHECK:
                base = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
                expected = f"{base}/healthz" if base else ""
                if (
                    expected
                    and url == expected
                    and not _is_market_host(url)
                    and not _is_xglobal_target(source, url)
                    and (not LIVE_BROKER_CONNECTION_ENABLED)
                ):
                    return self._record(
                        GateDecision(
                            allowed=True,
                            authorization_id=auth_id,
                            epoch=cur_epoch,
                            category=category,
                            source=source,
                            operation=operation,
                            caller=caller,
                            reason="SELF_HEALTHCHECK_ALLOWED",
                            timestamp_ms=now_ms,
                            url=url,
                        )
                    )
                return self._record(
                    GateDecision(
                        allowed=False,
                        authorization_id=auth_id,
                        epoch=cur_epoch,
                        category=category,
                        source=source,
                        operation=operation,
                        caller=caller,
                        reason="SELF_HEALTHCHECK_TARGET_INVALID",
                        timestamp_ms=now_ms,
                        url=url,
                    )
                )

        return self._record(
            GateDecision(
                allowed=False,
                authorization_id=auth_id,
                epoch=self.epoch,
                category=category,
                source=source,
                operation=operation,
                caller=caller,
                reason="FAIL_CLOSED_DEFAULT",
                timestamp_ms=now_ms,
                url=url,
            )
        )

    def require_operation(
        self,
        category: SourceCategory,
        source: str,
        operation: str,
        caller: str,
        *,
        epoch: int | None = None,
        url: str = "",
    ) -> GateDecision:
        decision = self.authorize(category, source, operation, caller, epoch=epoch, url=url)
        if not decision.allowed:
            raise CollectionBlockedError(decision)
        return decision

    def drop_if_stale(self, epoch: int, caller: str, *, category: SourceCategory = SourceCategory.MARKET_DATA) -> bool:
        """Retorna False e registra se o callback pertence a uma época revogada."""
        with self._lock:
            if int(epoch) == self._epoch:
                return True
            cur = self._epoch
        self._record(
            GateDecision(
                allowed=False,
                authorization_id=f"gate-{uuid.uuid4().hex[:16]}",
                epoch=cur,
                category=category,
                source="callback",
                operation="callback_dropped_stale_epoch",
                caller=caller,
                reason=f"STALE_EPOCH({epoch}!={cur})",
                timestamp_ms=int(time.time() * 1000),
            )
        )
        return False

    def register_revocation_event(self, ev: asyncio.Event) -> None:
        with self._lock:
            self._revocation_events.append(ev)

    def unregister_revocation_event(self, ev: asyncio.Event) -> None:
        with self._lock:
            self._revocation_events = [e for e in self._revocation_events if e is not ev]

    def register_client(self, client: Any, epoch: int, category: SourceCategory) -> None:
        """Registra conexão aberta. Recusa época vencida ou revogação em andamento (fail-closed)."""
        with self._lock:
            if int(epoch) != self._epoch or self._revocation_in_progress:
                decision = GateDecision(
                    allowed=False,
                    authorization_id=f"gate-{uuid.uuid4().hex[:16]}",
                    epoch=self._epoch,
                    category=category,
                    source="client_registry",
                    operation="register_client",
                    caller="collection_gate",
                    reason="STALE_EPOCH_OR_REVOCATION_IN_PROGRESS",
                    timestamp_ms=int(time.time() * 1000),
                    url="",
                )
                reject = True
            else:
                reject = False
                for entry in self._clients:
                    if entry[0] is client and entry[3] != CLIENT_CLOSED:
                        return
                self._clients.append([client, int(epoch), category, CLIENT_ACTIVE])
        if reject:
            self._record(decision)
            raise CollectionBlockedError(decision)

    def unregister_client(self, client: Any) -> None:
        """Remove do registro SOMENTE se o fechamento já foi confirmado (estado CLOSED)."""
        with self._lock:
            if self._close_confirmed(client) is not True:
                return
            self._clients = [
                e for e in self._clients if not (e[0] is client and e[3] == CLIENT_CLOSED)
            ]

    def client_state(self, client: Any) -> str | None:
        with self._lock:
            for e in self._clients:
                if e[0] is client:
                    return str(e[3])
        return None

    def client_registry_snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"client": type(e[0]).__name__, "epoch": e[1], "category": e[2].value, "state": e[3]}
                for e in self._clients
            ]

    def _set_client_state(self, client: Any, state: str) -> None:
        with self._lock:
            for e in self._clients:
                if e[0] is client:
                    e[3] = state

    def confirm_client_closed(self, client: Any) -> None:
        """Marca CLOSED e remove somente com confirmação explícita. Único caminho normal de saída do registro."""
        with self._lock:
            if not any(e[0] is client for e in self._clients):
                return
            if self._close_confirmed(client) is not True:
                for e in self._clients:
                    if e[0] is client:
                        e[3] = CLIENT_FAILED
                return
            for e in self._clients:
                if e[0] is client:
                    e[3] = CLIENT_CLOSED
            self._clients = [e for e in self._clients if not (e[0] is client and e[3] == CLIENT_CLOSED)]

    def mark_client_close_failed(self, client: Any) -> None:
        with self._lock:
            for e in self._clients:
                if e[0] is client:
                    e[3] = CLIENT_FAILED

    def start_named_task(
        self,
        name: str,
        coro_factory: Callable[[int], Awaitable[Any]],
        *,
        category: SourceCategory,
        source: str,
        caller: str,
    ) -> asyncio.Task[Any]:
        """Inicialização idempotente (single-flight) sob lock. Verifica o gate antes de criar."""
        with self._lock:
            existing = self._tasks.get(name)
            if existing is not None:
                task, ep, _cat = existing
                if not task.done() and ep == self._epoch:
                    return task
                self._tasks.pop(name, None)

            decision = self.authorize(category, source, f"start_task:{name}", caller)
            if not decision.allowed:
                raise CollectionBlockedError(decision)

            task_epoch = decision.epoch
            task = asyncio.create_task(coro_factory(task_epoch), name=name)
            self._tasks[name] = (task, task_epoch, category)

            def _cleanup(_t: asyncio.Task[Any]) -> None:
                with self._lock:
                    cur = self._tasks.get(name)
                    if cur is not None and cur[0] is _t:
                        self._tasks.pop(name, None)

            task.add_done_callback(_cleanup)
            return task

    def active_tasks(self, category: SourceCategory | None = None) -> list[str]:
        with self._lock:
            out: list[str] = []
            for name, (task, _ep, cat) in list(self._tasks.items()):
                if task.done():
                    self._tasks.pop(name, None)
                    continue
                if category is None or cat == category:
                    out.append(name)
            return out

    def active_clients_count(self, category: SourceCategory | None = None) -> int:
        """Clientes ainda rastreados sem fechamento confirmado (ACTIVE, CLOSING ou FAILED)."""
        with self._lock:
            return sum(
                1
                for _c, _ep, cat, state in self._clients
                if state != CLIENT_CLOSED and (category is None or cat == category)
            )

    async def revoke(
        self,
        *,
        category: SourceCategory | None = None,
        timeout_s: float = 5.0,
        reason: str = "REVOKED",
    ) -> RevocationResult:
        """Serializa revogações concorrentes: a segunda só começa depois que a primeira termina."""
        async with self._get_revoke_lock():
            return await self._revoke_locked(category=category, timeout_s=timeout_s, reason=reason)

    async def _revoke_locked(
        self,
        *,
        category: SourceCategory | None = None,
        timeout_s: float = 5.0,
        reason: str = "REVOKED",
    ) -> RevocationResult:
        """Barreira de revogação: incrementa época, cancela tarefas, aguarda término e fecha clientes."""
        with self._lock:
            prev_epoch = self._epoch
            self._epoch += 1
            new_epoch = self._epoch
            if category is None:
                self._test_authorizations.clear()
            else:
                self._test_authorizations.pop(category, None)

            to_cancel: list[tuple[str, asyncio.Task[Any]]] = []
            for name, (task, _ep, cat) in list(self._tasks.items()):
                if category is None or cat == category:
                    if not task.done():
                        task.cancel()
                        to_cancel.append((name, task))
                    else:
                        self._tasks.pop(name, None)

            clients_to_close: list[Any] = []
            for entry in self._clients:
                if category is None or entry[2] == category:
                    clients_to_close.append(entry[0])
            # Registro NÃO é limpo aqui: clientes permanecem rastreados até fechamento confirmado.
            self._revocation_in_progress = True

            events = list(self._revocation_events)

        try:
            for ev in events:
                try:
                    ev.set()
                except Exception:
                    log.warning("titan_gate revocation_event_set_failed")

            closed_count = 0
            residual_clients = 0
            for client in clients_to_close:
                self._set_client_state(client, CLIENT_CLOSING)
                confirmed = False
                failure = ""
                try:
                    stop_fn = getattr(client, "stop", None)
                    if callable(stop_fn):
                        stop_fn()
                    aclose_fn = getattr(client, "aclose", None)
                    close_fn = getattr(client, "close", None)
                    if callable(aclose_fn):
                        await asyncio.wait_for(aclose_fn(), timeout=timeout_s)
                    elif callable(close_fn):
                        close_fn()
                    else:
                        failure = "NO_CLOSE_METHOD"
                    if not failure:
                        confirmed = self._close_confirmed(client)
                        if not confirmed:
                            failure = "CLOSE_NOT_CONFIRMED"
                except asyncio.TimeoutError:
                    failure = "CLOSE_TIMEOUT"
                except Exception as exc:
                    failure = f"CLOSE_ERROR:{type(exc).__name__}"
                if confirmed is True:
                    self.confirm_client_closed(client)
                    if self.client_state(client) is not None:
                        confirmed = False
                        failure = "CLOSE_NOT_CONFIRMED"
                if confirmed is True:
                    closed_count += 1
                else:
                    self.mark_client_close_failed(client)
                    residual_clients += 1
                    log.warning(
                        "titan_gate revoke_close_failed client=%s failure=%s epoch=%s",
                        type(client).__name__,
                        failure,
                        new_epoch,
                    )
        finally:
            with self._lock:
                self._revocation_in_progress = False

        residual_tasks: list[str] = []
        if to_cancel:
            _done, _pending = await asyncio.wait(
                [t for _, t in to_cancel],
                timeout=timeout_s,
            )
            for name, task in to_cancel:
                if not task.done():
                    residual_tasks.append(name)
                else:
                    try:
                        task.exception()
                    except (asyncio.CancelledError, Exception):
                        pass
                    with self._lock:
                        cur = self._tasks.get(name)
                        if cur is not None and cur[0] is task:
                            self._tasks.pop(name, None)

        stop_condition = bool(residual_tasks) or residual_clients > 0
        result = RevocationResult(
            ok=not stop_condition,
            previous_epoch=prev_epoch,
            new_epoch=new_epoch,
            cancelled_tasks=len(to_cancel),
            closed_clients=closed_count,
            residual_tasks=tuple(residual_tasks),
            residual_clients=residual_clients,
            stop_condition=stop_condition,
            reason=f"STOP_CONDITION:{reason}" if stop_condition else reason,
        )
        self._record(
            GateDecision(
                allowed=False,
                authorization_id=f"revoke-{uuid.uuid4().hex[:12]}",
                epoch=new_epoch,
                category=category or SourceCategory.MARKET_DATA,
                source="revocation_barrier",
                operation="revoke",
                caller="collection_gate",
                reason=result.reason,
                timestamp_ms=int(time.time() * 1000),
            )
        )
        return result

    @staticmethod
    def _close_confirmed(client: Any) -> bool:
        """Fechamento confirmado somente quando close_confirmed fornece explicitamente o booleano True."""
        try:
            marker = getattr(client, "close_confirmed")
            value = marker() if callable(marker) else marker
            return value is True
        except Exception:
            return False

    def _get_revoke_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._revoke_lock is None or self._revoke_lock_loop is not loop:
            self._revoke_lock = asyncio.Lock()
            self._revoke_lock_loop = loop
        return self._revoke_lock

    def revoke_sync(self, *, category: SourceCategory | None = None, reason: str = "REVOKED_SYNC") -> int:
        with self._lock:
            self._epoch += 1
            new_epoch = self._epoch
            if category is None:
                self._test_authorizations.clear()
            else:
                self._test_authorizations.pop(category, None)
            for _name, (task, _ep, cat) in list(self._tasks.items()):
                if (category is None or cat == category) and not task.done():
                    task.cancel()
            for client, _ep, cat, _state in list(self._clients):
                if category is None or cat == category:
                    stop_fn = getattr(client, "stop", None)
                    if callable(stop_fn):
                        stop_fn()
            for ev in list(self._revocation_events):
                try:
                    ev.set()
                except Exception:
                    pass
        self._record(
            GateDecision(
                allowed=False,
                authorization_id=f"revoke-{uuid.uuid4().hex[:12]}",
                epoch=new_epoch,
                category=category or SourceCategory.MARKET_DATA,
                source="revocation_barrier",
                operation="revoke_sync",
                caller="collection_gate",
                reason=reason,
                timestamp_ms=int(time.time() * 1000),
            )
        )
        return new_epoch

    def record_bridge_attempt(
        self,
        *,
        client_ip: str,
        body_bytes: int,
        declared_candles: int | None,
        status_code: int,
        reason: str,
        authorization_id: str,
    ) -> dict[str, Any]:
        """Registra tentativa de POST /candles SEM armazenar payload de candles."""
        entry = {
            "timestamp_ms": int(time.time() * 1000),
            "client_ip": str(client_ip)[:64],
            "body_bytes": int(body_bytes),
            "declared_candles": declared_candles,
            "status_code": int(status_code),
            "reason": str(reason),
            "authorization_id": str(authorization_id),
        }
        with self._lock:
            self._bridge_audit.append(entry)
        log.warning(
            "titan_bridge_attempt ip=%s bytes=%s declared_candles=%s status=%s reason=%s auth_id=%s",
            entry["client_ip"],
            entry["body_bytes"],
            entry["declared_candles"],
            entry["status_code"],
            entry["reason"],
            entry["authorization_id"],
        )
        return entry


# ---------------------------------------------------------------------------
# Wrappers de clientes (único local autorizado a instanciar clientes externos)
# ---------------------------------------------------------------------------


class GatedAsyncHttpClient:
    """Wrapper sobre httpx.AsyncClient que reconsulta o gate e a época em CADA operação."""

    def __init__(
        self,
        gate: CollectionGate,
        *,
        category: SourceCategory,
        source: str,
        caller: str,
        epoch: int,
        url: str = "",
        client_kwargs: dict[str, Any] | None = None,
    ) -> None:
        self._gate = gate
        self._category = category
        self._source = source
        self._caller = caller
        self._epoch = epoch
        self._url = url
        self._closed = False
        import httpx

        self._client = httpx.AsyncClient(**(client_kwargs or {}))
        self._gate.register_client(self, epoch, category)

    def _check(self, op: str, url: str) -> GateDecision:
        if self._closed:
            raise CollectionBlockedError(
                GateDecision(
                    allowed=False,
                    authorization_id=f"closed-{uuid.uuid4().hex[:12]}",
                    epoch=self._gate.epoch,
                    category=self._category,
                    source=self._source,
                    operation=op,
                    caller=self._caller,
                    reason="CLIENT_CLOSED",
                    timestamp_ms=int(time.time() * 1000),
                    url=str(url),
                )
            )
        return self._gate.require_operation(
            self._category,
            self._source,
            op,
            self._caller,
            epoch=self._epoch,
            url=str(url),
        )

    async def get(self, url: str, **kwargs: Any) -> Any:
        self._check("http_get", url)
        return await self._client.get(url, **kwargs)

    async def post(self, url: str, **kwargs: Any) -> Any:
        self._check("http_post", url)
        return await self._client.post(url, **kwargs)

    async def request(self, method: str, url: str, **kwargs: Any) -> Any:
        self._check(f"http_{method.lower()}", url)
        return await self._client.request(method, url, **kwargs)

    async def aclose(self) -> None:
        self._gate._set_client_state(self, CLIENT_CLOSING)
        try:
            await self._client.aclose()
        except Exception:
            self._gate.mark_client_close_failed(self)
            log.warning("titan_gate http_client_close_failed")
            raise
        self._closed = True
        self._gate.confirm_client_closed(self)

    def close_confirmed(self) -> bool:
        return self._closed is True

    async def __aenter__(self) -> "GatedAsyncHttpClient":
        self._check("http_client_enter", self._url)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()


def create_async_http_client(
    *,
    category: SourceCategory,
    source: str,
    caller: str,
    gate: CollectionGate | None = None,
    url: str = "",
    **client_kwargs: Any,
) -> GatedAsyncHttpClient:
    """Fábrica única de clientes HTTP assíncronos. Verifica o gate ANTES de criar."""
    g = gate or get_gate()
    decision = g.require_operation(category, source, "create_http_client", caller, url=url)
    return GatedAsyncHttpClient(
        g,
        category=category,
        source=source,
        caller=caller,
        epoch=decision.epoch,
        url=url,
        client_kwargs=client_kwargs,
    )


def gated_urllib_get_bytes(
    url: str,
    *,
    category: SourceCategory,
    source: str,
    caller: str,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
    gate: CollectionGate | None = None,
    epoch: int | None = None,
) -> bytes:
    """Único local autorizado a usar urllib.request.urlopen para chamadas externas."""
    g = gate or get_gate()
    g.require_operation(category, source, "urllib_get", caller, epoch=epoch, url=url)
    import urllib.request

    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def gated_urllib_post_bytes(
    url: str,
    data: bytes,
    *,
    category: SourceCategory,
    source: str,
    caller: str,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
    gate: CollectionGate | None = None,
    epoch: int | None = None,
) -> bytes:
    """Único local autorizado a fazer POST via urllib.request.urlopen."""
    g = gate or get_gate()
    g.require_operation(category, source, "urllib_post", caller, epoch=epoch, url=url)
    import urllib.request

    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def gated_sync_http_get(
    url: str,
    *,
    category: SourceCategory,
    source: str,
    caller: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
    follow_redirects: bool = True,
    gate: CollectionGate | None = None,
    epoch: int | None = None,
) -> Any:
    """Único local autorizado a usar httpx.Client síncrono."""
    g = gate or get_gate()
    g.require_operation(category, source, "http_sync_get", caller, epoch=epoch, url=url)
    import httpx

    with httpx.Client(timeout=timeout, follow_redirects=follow_redirects, headers=headers) as client:
        return client.get(url, params=params)


class GatedWebSocketContext:
    """Context manager que valida o gate ANTES de abrir websockets.connect e registra o socket."""

    def __init__(
        self,
        gate: CollectionGate,
        *,
        category: SourceCategory,
        source: str,
        caller: str,
        url: str,
        epoch: int,
        ws_kwargs: dict[str, Any],
    ) -> None:
        self._gate = gate
        self._category = category
        self._source = source
        self._caller = caller
        self._url = url
        self._epoch = epoch
        self._ws_kwargs = ws_kwargs
        self._cm: Any = None
        self._ws: Any = None

    async def __aenter__(self) -> Any:
        self._gate.require_operation(
            self._category, self._source, "ws_connect", self._caller, epoch=self._epoch, url=self._url
        )
        import websockets

        self._cm = websockets.connect(self._url, **self._ws_kwargs)
        self._ws = await self._cm.__aenter__()
        self._gate.register_client(self, self._epoch, self._category)
        return self._ws

    def close_confirmed(self) -> bool:
        return getattr(self, "_close_confirmed", False) is True

    async def aclose(self) -> None:
        """Fecha o WebSocket. Falha ou estado não confirmado mantém o cliente registrado como FAILED."""
        if getattr(self, "_close_confirmed", False) is True:
            self._gate.confirm_client_closed(self)
            return
        self._gate._set_client_state(self, CLIENT_CLOSING)
        try:
            if self._ws is not None:
                await self._ws.close()
                closed_flag = getattr(self._ws, "closed", None)
                if closed_flag is False:
                    raise RuntimeError("WS_CLOSE_NOT_CONFIRMED")
            if self._cm is not None:
                await self._cm.__aexit__(None, None, None)
        except Exception:
            self._close_confirmed = False
            self._gate.mark_client_close_failed(self)
            log.warning("titan_gate ws_close_failed url_tracked=1")
            raise
        self._close_confirmed = True
        self._cm = None
        self._ws = None
        self._gate.confirm_client_closed(self)

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()


def connect_websocket(
    url: str,
    *,
    category: SourceCategory,
    source: str,
    caller: str,
    gate: CollectionGate | None = None,
    epoch: int | None = None,
    **ws_kwargs: Any,
) -> GatedWebSocketContext:
    """Fábrica única de WebSocket externo. Verifica o gate antes de abrir."""
    g = gate or get_gate()
    decision = g.require_operation(category, source, "ws_prepare", caller, epoch=epoch, url=url)
    return GatedWebSocketContext(
        g,
        category=category,
        source=source,
        caller=caller,
        url=url,
        epoch=decision.epoch,
        ws_kwargs=ws_kwargs,
    )


# ---------------------------------------------------------------------------
# Proveniência transacional (tabela separada em cada arquivo SQLite)
# ---------------------------------------------------------------------------

PROVENANCE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS candle_provenance (
  candle_table TEXT NOT NULL,
  symbol TEXT NOT NULL,
  domain TEXT NOT NULL DEFAULT '',
  interval TEXT NOT NULL,
  open_time_ms INTEGER NOT NULL,
  content_sha256 TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL,
  received_at_ms INTEGER NOT NULL,
  authorization_id TEXT NOT NULL,
  ingest_path TEXT NOT NULL,
  ingestion_type TEXT NOT NULL,
  PRIMARY KEY (candle_table, symbol, domain, interval, open_time_ms)
);
"""


def ensure_provenance_table(conn: sqlite3.Connection) -> None:
    conn.execute(PROVENANCE_TABLE_SQL)


def record_provenance_in_tx(
    conn: sqlite3.Connection,
    *,
    candle_table: str,
    symbol: str,
    interval: str,
    open_time_ms: int,
    source: str,
    received_at_ms: int,
    authorization_id: str,
    ingest_path: str,
    ingestion_type: IngestionType | str,
    domain: str = "",
    content_sha256: str = "",
) -> None:
    """Grava proveniência na MESMA transação SQLite do candle (sem commit próprio)."""
    itype = ingestion_type.value if isinstance(ingestion_type, IngestionType) else str(ingestion_type)
    conn.execute(
        """INSERT OR IGNORE INTO candle_provenance
           (candle_table, symbol, domain, interval, open_time_ms, content_sha256,
            source, received_at_ms, authorization_id, ingest_path, ingestion_type)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            str(candle_table),
            str(symbol),
            str(domain),
            str(interval),
            int(open_time_ms),
            str(content_sha256),
            str(source),
            int(received_at_ms),
            str(authorization_id),
            str(ingest_path),
            itype,
        ),
    )


def get_candle_provenance(
    conn: sqlite3.Connection,
    *,
    candle_table: str,
    symbol: str,
    interval: str,
    open_time_ms: int,
    domain: str = "",
) -> dict[str, Any]:
    """Lê proveniência verificável. Candles antigos sem registro retornam LEGADO/DESCONHECIDO."""
    row = conn.execute(
        """SELECT candle_table, symbol, domain, interval, open_time_ms, content_sha256,
                  source, received_at_ms, authorization_id, ingest_path, ingestion_type
           FROM candle_provenance
           WHERE candle_table=? AND symbol=? AND domain=? AND interval=? AND open_time_ms=?""",
        (str(candle_table), str(symbol), str(domain), str(interval), int(open_time_ms)),
    ).fetchone()
    if row is not None:
        return {
            "candle_table": row[0],
            "symbol": row[1],
            "domain": row[2],
            "interval": row[3],
            "open_time_ms": row[4],
            "content_sha256": row[5],
            "source": row[6],
            "received_at_ms": row[7],
            "authorization_id": row[8],
            "ingest_path": row[9],
            "ingestion_type": row[10],
            "legacy": False,
        }
    return {
        "candle_table": str(candle_table),
        "symbol": str(symbol),
        "domain": str(domain),
        "interval": str(interval),
        "open_time_ms": int(open_time_ms),
        "content_sha256": "",
        "source": "LEGADO/DESCONHECIDO",
        "received_at_ms": None,
        "authorization_id": "LEGADO/DESCONHECIDO",
        "ingest_path": "LEGADO/DESCONHECIDO",
        "ingestion_type": IngestionType.STORED_READ.value,
        "legacy": True,
    }


_DEFAULT_GATE = CollectionGate()


def get_gate() -> CollectionGate:
    return _DEFAULT_GATE
