"""Diagnóstico operacional interno e econômico para produção (Frente AQ).

Características obrigatórias:
- 100% sob demanda (zero polling em segundo plano, zero tráfego artificial, zero custo pago).
- Nunca apaga dados automaticamente para liberar espaço (auto_delete_enabled=False).
- Nunca apresenta armazenamento efêmero como persistente.
- Nunca expõe segredos, senhas, tokens ou cookies.
- Preserva integralmente as 12 travas permanentes (DECISION=AGUARDAR).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

DEFAULT_VOLUME_LIMIT_BYTES = 500 * 1024 * 1024  # 500 MB (Railway Free volume)
VOLUME_WARNING_PCT = 75.0
VOLUME_CRITICAL_PCT = 90.0

PERMANENT_LOCKS: dict[str, Any] = {
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "LIVE_COLLECTION_ENABLED": False,
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "predictive_influence_authorized": False,
    "can_override_operational_contract": False,
    "can_change_decision_from_aguardar": False,
    "DECISION": "AGUARDAR",
}

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "connect-src 'self'; "
        "script-src 'self'; "
        "worker-src 'self'; "
        "frame-src 'none'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:"
    ),
}


def resolve_app_commit() -> str:
    """Resolve commit ativo priorizando RENDER_GIT_COMMIT e RAILWAY_GIT_COMMIT_SHA."""
    for env_key in ("RENDER_GIT_COMMIT", "RAILWAY_GIT_COMMIT_SHA", "GIT_COMMIT_SHA"):
        value = (os.environ.get(env_key) or "").strip()
        if value:
            return value
    return "dev"


def detect_provider_metadata() -> dict[str, Any]:
    """Lê apenas metadados não-secretos do provedor de hospedagem."""
    if os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_PROJECT_ID") or os.environ.get("RAILWAY_DEPLOYMENT_ID"):
        return {
            "provider": "railway",
            "environment": os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_ENVIRONMENT_NAME") or "production",
            "deployment_id": os.environ.get("RAILWAY_DEPLOYMENT_ID") or None,
            "service_name": os.environ.get("RAILWAY_SERVICE_NAME") or "titan-vision-ai",
            "region": os.environ.get("RAILWAY_REPLICA_REGION") or None,
            "volume_mount_path": os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.environ.get("TITAN_DATA_DIR") or None,
            "keepalive_enabled": (os.environ.get("TITAN_KEEPALIVE_ENABLED") or "False").strip().lower() in ("1", "true", "yes"),
            "consumption_note": "Railway Free Plan (US$ 0/mês, sleepApplication habilitado; consumo detalhado consultável via painel/MCP do Railway sem polling contínuo).",
        }
    if os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID"):
        return {
            "provider": "render",
            "environment": "production",
            "deployment_id": os.environ.get("RENDER_GIT_COMMIT") or None,
            "service_name": os.environ.get("RENDER_SERVICE_NAME") or "titan-vision-ai",
            "region": None,
            "volume_mount_path": os.environ.get("TITAN_DATA_DIR") or None,
            "keepalive_enabled": (os.environ.get("TITAN_KEEPALIVE_ENABLED") or "False").strip().lower() in ("1", "true", "yes"),
            "consumption_note": "Render Free (sem cobrança obrigatória).",
        }
    return {
        "provider": "local",
        "environment": "local",
        "deployment_id": None,
        "service_name": "titan-vision-ai",
        "region": None,
        "volume_mount_path": os.environ.get("TITAN_DATA_DIR") or None,
        "keepalive_enabled": False,
        "consumption_note": "Execução local/teste (custo zero).",
    }


def classify_storage_persistence(db_path: Path) -> dict[str, Any]:
    """Classifica honestamente se o diretório de dados é volume persistente montado ou efêmero."""
    resolved = db_path.expanduser().resolve()
    parent = resolved.parent
    railway_mount = (os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or "").strip()
    titan_data_dir = (os.environ.get("TITAN_DATA_DIR") or "").strip()

    is_mount = False
    try:
        is_mount = os.path.ismount(str(parent))
    except OSError:
        is_mount = False

    if railway_mount and str(parent).startswith(str(Path(railway_mount).resolve())):
        storage_class = "persistent_volume"
        is_persistent = True
        reason = "RAILWAY_VOLUME_MOUNT_PATH confirmado."
    elif is_mount and str(parent) != "/":
        storage_class = "persistent_volume"
        is_persistent = True
        reason = "Ponto de montagem dedicado detectado em OS."
    elif titan_data_dir and str(parent) == "/data" and parent.exists():
        storage_class = "persistent_volume_configured"
        is_persistent = True
        reason = "TITAN_DATA_DIR=/data configurado."
    else:
        storage_class = "ephemeral_or_local_fs"
        is_persistent = False
        reason = "Diretório local sem ponto de montagem dedicado confirmado (não classificar como volume persistente em nuvem)."

    return {
        "storage_class": storage_class,
        "is_persistent": is_persistent,
        "data_dir": str(parent),
        "reason": reason,
    }


def compute_volume_space_diagnostics(
    data_dir: Path,
    *,
    configured_limit_bytes: int | None = None,
    override_used_bytes: int | None = None,
    override_total_bytes: int | None = None,
) -> dict[str, Any]:
    """Diagnostica espaço do volume/diretório com alertas de limite, sem nunca apagar dados."""
    target = data_dir.expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)

    if configured_limit_bytes is None:
        raw_mb = (os.environ.get("TITAN_VOLUME_LIMIT_MB") or "").strip()
        if raw_mb.isdigit() and int(raw_mb) > 0:
            configured_limit_bytes = int(raw_mb) * 1024 * 1024
        elif str(target) == "/data" or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH"):
            configured_limit_bytes = DEFAULT_VOLUME_LIMIT_BYTES

    disk = shutil.disk_usage(target)
    total_bytes = override_total_bytes if override_total_bytes is not None else disk.total
    used_bytes = override_used_bytes if override_used_bytes is not None else disk.used

    # Calcula também o uso específico de arquivos dentro do diretório de dados
    dir_bytes = 0
    try:
        for entry in target.rglob("*"):
            if entry.is_file():
                try:
                    dir_bytes += entry.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass

    effective_total = min(total_bytes, configured_limit_bytes) if configured_limit_bytes else total_bytes
    effective_used = override_used_bytes if override_used_bytes is not None else (
        dir_bytes if (configured_limit_bytes and total_bytes > configured_limit_bytes) else used_bytes
    )
    effective_free = max(0, effective_total - effective_used)
    usage_pct = round((effective_used / effective_total) * 100.0, 2) if effective_total > 0 else 0.0

    if usage_pct >= VOLUME_CRITICAL_PCT:
        alert_level = "CRITICAL"
        alert_message = f"Volume em {usage_pct:.2f}% do limite ({VOLUME_CRITICAL_PCT:.0f}%+). Backup externo e revisão manual recomendados; nenhum dado é apagado automaticamente."
    elif usage_pct >= VOLUME_WARNING_PCT:
        alert_level = "WARNING"
        alert_message = f"Volume em {usage_pct:.2f}% do limite ({VOLUME_WARNING_PCT:.0f}%+). Monitorar crescimento; nenhum dado é apagado automaticamente."
    else:
        alert_level = "OK"
        alert_message = None

    return {
        "path": str(target),
        "total_bytes": effective_total,
        "used_bytes": effective_used,
        "free_bytes": effective_free,
        "data_dir_bytes": dir_bytes,
        "usage_pct": usage_pct,
        "warning_threshold_pct": VOLUME_WARNING_PCT,
        "critical_threshold_pct": VOLUME_CRITICAL_PCT,
        "alert_level": alert_level,
        "alert_message": alert_message,
        "auto_delete_enabled": False,
    }


def inspect_sqlite_health(db_path: Path) -> dict[str, Any]:
    """Audita estado do SQLite (WAL, synchronous, busy_timeout, quick_check, tamanhos)."""
    resolved = db_path.expanduser().resolve()
    exists = resolved.exists()
    wal_path = Path(f"{resolved}-wal")
    shm_path = Path(f"{resolved}-shm")

    db_bytes = resolved.stat().st_size if exists else 0
    wal_bytes = wal_path.stat().st_size if wal_path.exists() else 0
    shm_bytes = shm_path.stat().st_size if shm_path.exists() else 0

    journal_mode = None
    synchronous = None
    busy_timeout = None
    integrity = "missing"
    table_count = 0
    error = None

    if exists:
        conn = None
        try:
            conn = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True, timeout=5.0)
            jm_row = conn.execute("PRAGMA journal_mode").fetchone()
            journal_mode = str(jm_row[0]).lower() if jm_row else None
            sync_row = conn.execute("PRAGMA synchronous").fetchone()
            synchronous = int(sync_row[0]) if sync_row else None
            bt_row = conn.execute("PRAGMA busy_timeout").fetchone()
            busy_timeout = int(bt_row[0]) if bt_row else None
            qc_row = conn.execute("PRAGMA quick_check").fetchone()
            integrity = str(qc_row[0]) if qc_row else "unknown"
            tc_row = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()
            table_count = int(tc_row[0]) if tc_row else 0
        except sqlite3.DatabaseError as exc:
            integrity = "error"
            error = f"{type(exc).__name__}: {exc}"
        finally:
            if conn is not None:
                conn.close()

    return {
        "path": str(resolved),
        "exists": exists,
        "db_bytes": db_bytes,
        "wal_bytes": wal_bytes,
        "shm_bytes": shm_bytes,
        "total_sqlite_bytes": db_bytes + wal_bytes + shm_bytes,
        "journal_mode": journal_mode,
        "wal_enabled": journal_mode == "wal",
        "synchronous": synchronous,
        "busy_timeout_ms": busy_timeout,
        "integrity_check": integrity,
        "healthy": exists and integrity == "ok" and journal_mode == "wal",
        "table_count": table_count,
        "error": error,
        "storage": classify_storage_persistence(resolved),
    }


def restore_sqlite_backup(backup_path: str | Path, target_db_path: str | Path) -> dict[str, Any]:
    """Restaura um backup SQLite de forma segura e verificada.

    - Valida PRAGMA integrity_check no arquivo de backup ANTES de tocar no destino.
    - Preserva cópia do destino anterior se existir, nunca apagando evidências silenciosamente.
    - Escreve em arquivo temporário no diretório de destino e troca atomicamente com os.replace.
    """
    src = Path(backup_path).expanduser().resolve()
    dst = Path(target_db_path).expanduser().resolve()
    if not src.exists() or not src.is_file():
        raise FileNotFoundError(f"Arquivo de backup não encontrado: {src}")
    if src == dst:
        raise ValueError("O arquivo de backup não pode ser o mesmo caminho do banco de destino.")

    # 1. Validar integridade do backup antes de qualquer alteração
    src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        check = src_conn.execute("PRAGMA integrity_check").fetchone()
        integrity = str(check[0]) if check else "no_result"
        if integrity != "ok":
            raise sqlite3.DatabaseError(f"Backup SQLite corrompido ou inválido: {integrity}")
    finally:
        src_conn.close()

    # 2. Copiar via API online backup para arquivo temporário no diretório de destino
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.restore-", suffix=".sqlite3", dir=str(dst.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    preserved_previous: str | None = None

    try:
        os.chmod(tmp_path, 0o600)
        s_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        d_conn = sqlite3.connect(tmp_path)
        try:
            s_conn.backup(d_conn)
            d_conn.execute("PRAGMA journal_mode=WAL")
            d_check = d_conn.execute("PRAGMA integrity_check").fetchone()
            if not d_check or str(d_check[0]) != "ok":
                raise sqlite3.DatabaseError(f"Falha na validação pós-cópia do restore: {d_check}")
        finally:
            d_conn.close()
            s_conn.close()

        # Preserva cópia do banco anterior caso exista
        if dst.exists():
            preserved_path = dst.with_name(f"{dst.name}.pre-restore-{int(time.time())}.sqlite3")
            shutil.copy2(dst, preserved_path)
            preserved_previous = str(preserved_path)

        # Remove sidecars antigos (-wal/-shm) do banco substituído antes do replace atômico
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{dst}{suffix}")
            if sidecar.exists():
                sidecar.unlink()

        os.replace(tmp_path, dst)

        digest = hashlib.sha256()
        with dst.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)

        return {
            "ok": True,
            "restored_path": str(dst),
            "size_bytes": dst.stat().st_size,
            "sha256": digest.hexdigest(),
            "integrity": "ok",
            "preserved_previous_path": preserved_previous,
        }
    finally:
        tmp_path.unlink(missing_ok=True)


class OpsDiagnosticsTracker:
    """Rastreador em memória leve (zero polling, zero I/O contínuo) para /api/ops-diagnostics."""

    def __init__(self, db_path: Path, *, max_errors: int = 25):
        self.db_path = Path(db_path)
        self.started_at_ms = int(time.time() * 1000)
        self._lock = threading.Lock()
        self._last_healthcheck: dict[str, Any] = {
            "ok": True,
            "timestamp_ms": self.started_at_ms,
            "count": 0,
        }
        self._last_backup: dict[str, Any] | None = None
        self._ws_active = 0
        self._ws_total_connections = 0
        self._ws_total_disconnects = 0
        self._recent_errors: deque[dict[str, Any]] = deque(maxlen=max_errors)

    def record_healthcheck(self, ok: bool = True) -> None:
        with self._lock:
            self._last_healthcheck = {
                "ok": bool(ok),
                "timestamp_ms": int(time.time() * 1000),
                "count": int(self._last_healthcheck.get("count", 0)) + 1,
            }

    def record_backup(self, metadata: dict[str, Any]) -> None:
        with self._lock:
            self._last_backup = {
                "timestamp_ms": int(time.time() * 1000),
                "size_bytes": metadata.get("size_bytes"),
                "sha256": metadata.get("sha256"),
                "integrity": metadata.get("integrity"),
            }

    def record_ws_connect(self) -> None:
        with self._lock:
            self._ws_active += 1
            self._ws_total_connections += 1

    def record_ws_disconnect(self) -> None:
        with self._lock:
            self._ws_active = max(0, self._ws_active - 1)
            self._ws_total_disconnects += 1

    def record_error(self, source: str, error_type: str, message: str) -> None:
        sanitized = str(message)[:240]
        with self._lock:
            self._recent_errors.append(
                {
                    "timestamp_ms": int(time.time() * 1000),
                    "source": str(source)[:60],
                    "error_type": str(error_type)[:80],
                    "message": sanitized,
                }
            )

    def snapshot(self, *, neon_status: dict[str, Any] | None = None) -> dict[str, Any]:
        now_ms = int(time.time() * 1000)
        sqlite_health = inspect_sqlite_health(self.db_path)
        volume = compute_volume_space_diagnostics(self.db_path.parent)
        provider = detect_provider_metadata()

        with self._lock:
            last_hc = dict(self._last_healthcheck)
            last_backup = dict(self._last_backup) if self._last_backup else None
            ws_state = {
                "active_connections": self._ws_active,
                "total_connections": self._ws_total_connections,
                "total_disconnects": self._ws_total_disconnects,
                "reconnects_observed": max(0, self._ws_total_connections - 1),
            }
            recent_errors = list(self._recent_errors)

        service_status = "healthy" if (last_hc.get("ok") and sqlite_health.get("healthy")) else "degraded"

        return {
            "service_status": service_status,
            "generated_at_ms": now_ms,
            "uptime_seconds": round((now_ms - self.started_at_ms) / 1000.0, 2),
            "active_commit": resolve_app_commit(),
            "provider": provider,
            "last_healthcheck": last_hc,
            "database": sqlite_health,
            "volume": volume,
            "last_backup": last_backup,
            "websocket": ws_state,
            "recent_errors": recent_errors,
            "neon_persistence": neon_status,
            "monitoring_mode": "on_demand_zero_background_traffic",
            "permanent_locks": dict(PERMANENT_LOCKS),
        }
