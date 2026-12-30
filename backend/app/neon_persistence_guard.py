"""Hardened, forward-compatible Neon PostgreSQL snapshot guard for TITAN SQLite WAL.

Endereça as 7 lacunas técnicas identificadas na auditoria da PR #37 (sqlite_backup.py)
e integra-se de forma fail-safe ao ciclo de inicialização/encerramento do app:
1. Bootstrap DDL idempotente (CREATE TABLE IF NOT EXISTS titan_sqlite_snapshots).
2. Validação de esquema forward-compatible (permite migrações futuras do Store em vez de
   travar o boot por igualdade estrita de DDL quando novas tabelas/índices são adicionados).
3. Retries limitados com backoff exponencial e teto máximo para cold starts do Neon Free.
4. Leitura dinâmica de DATABASE_URL, exigência de sslmode=require e sanitização de DSN/erros.
5. Lock distribuído (pg_advisory_xact_lock) na escrita e poda de snapshots entre réplicas.
6. Métricas estruturadas de sucesso/falha (SnapshotMetrics) e confirmação explícita de commit.
7. Preservação de arquivo SQLite local corrompido antes de substituição atômica (os.replace)
   e fallback local SQLite WAL sem bloquear o boot quando o Neon estiver indisponível.

NOTA DE SEGURANÇA:
- Não altera credenciais, conexões ou infraestrutura de produção.
- Não exige alteração em backend/requirements.txt (importa psycopg apenas sob demanda quando habilitado).
- Mantém REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, staging_validated=False e decisão operacional AGUARDAR intactos.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

LOG = logging.getLogger("titan.persistence.neon_guard")

SNAPSHOT_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS titan_sqlite_snapshots (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    payload BYTEA NOT NULL,
    sha256 TEXT NOT NULL,
    uncompressed_bytes BIGINT NOT NULL,
    app_commit TEXT NOT NULL DEFAULT 'dev'
)
""".strip()

# Chave fixa determinística para pg_advisory_xact_lock (namespace TITAN snapshot writer)
SNAPSHOT_ADVISORY_LOCK_KEY = 71740037
DEFAULT_SNAPSHOT_KEEP = 3
DEFAULT_CONNECT_TIMEOUT_S = 10
DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_BACKOFF_S = 0.5
MAX_RETRIES_CAP = 5
MAX_BACKOFF_S = 10.0
MAX_TOTAL_BACKOFF_S = 30.0
DEFAULT_SNAPSHOT_INTERVAL_S = 900.0
DEFAULT_SHUTDOWN_TIMEOUT_S = 10.0

# Tabelas mínimas que caracterizam um banco operacional válido do TITAN
CORE_OPERATIONAL_TABLES: frozenset[str] = frozenset({"candles"})

_DSN_CRED_RE = re.compile(r"(postgres(?:ql)?://)([^:@/\s]+):([^@/\s]+)@", re.IGNORECASE)
_PWD_PARAM_RE = re.compile(r'(password\s*=\s*)([^\s&;\'"]+)', re.IGNORECASE)


@dataclass
class SnapshotMetrics:
    """Telemetria estruturada do ciclo de persistência remota (sem expor credenciais)."""

    attempts: int = 0
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    last_success_ms: int | None = None
    last_failure_ms: int | None = None
    last_error_type: str | None = None
    last_error_message: str | None = None
    last_compressed_bytes: int = 0
    last_uncompressed_bytes: int = 0
    last_sha256: str | None = None
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempts": self.attempts,
            "successes": self.successes,
            "failures": self.failures,
            "consecutive_failures": self.consecutive_failures,
            "last_success_ms": self.last_success_ms,
            "last_failure_ms": self.last_failure_ms,
            "last_error_type": self.last_error_type,
            "last_error_message": self.last_error_message,
            "last_compressed_bytes": self.last_compressed_bytes,
            "last_uncompressed_bytes": self.last_uncompressed_bytes,
            "last_sha256": self.last_sha256,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class NeonPersistenceConfig:
    """Parâmetros limitados para o ciclo de vida da persistência remota Neon."""

    database_url: str | None = None
    keep: int = DEFAULT_SNAPSHOT_KEEP
    connect_timeout_s: int = DEFAULT_CONNECT_TIMEOUT_S
    max_retries: int = DEFAULT_MAX_RETRIES
    base_backoff_s: float = DEFAULT_BASE_BACKOFF_S
    max_backoff_s: float = MAX_BACKOFF_S
    max_total_backoff_s: float = MAX_TOTAL_BACKOFF_S
    snapshot_interval_s: float = DEFAULT_SNAPSHOT_INTERVAL_S
    shutdown_timeout_s: float = DEFAULT_SHUTDOWN_TIMEOUT_S
    enable_periodic_loop: bool = True


def get_database_url(explicit_url: str | None = None) -> str:
    """Lê DATABASE_URL dinamicamente em tempo de execução (nunca congelada no import)."""
    raw = explicit_url if explicit_url is not None else os.environ.get("DATABASE_URL", "")
    return raw.strip()


def enforce_sslmode_require(dsn: str) -> str:
    """Garante sslmode=require para conexões Neon (rejeita sslmode=disable/allow/prefer)."""
    clean = dsn.strip()
    if not clean:
        raise ValueError("DATABASE_URL vazia")
    parts = urlsplit(clean)
    if parts.scheme not in ("postgres", "postgresql"):
        raise ValueError(f"Esquema DSN não suportado: {parts.scheme!r}")
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    mode = query.get("sslmode", "").strip().lower()
    if mode in ("disable", "allow", "prefer"):
        raise ValueError(f"sslmode inseguro para Neon: {mode!r}; exigido 'require' ou superior")
    if not mode:
        query["sslmode"] = "require"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def sanitize_dsn(dsn: str) -> str:
    """Remove usuário e senha de uma DSN antes de qualquer emissão em log."""
    try:
        parts = urlsplit(dsn.strip())
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
        netloc = f"***:***@{host}{port}" if (parts.username or parts.password) else f"{host}{port}"
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except Exception:
        return "<redacted-dsn>"


def redact_credentials(text: str) -> str:
    """Remove credenciais embutidas em URLs ou parâmetros password= de mensagens de erro."""
    if not text:
        return ""
    redacted = _DSN_CRED_RE.sub(r"\1***:***@", str(text))
    redacted = _PWD_PARAM_RE.sub(r"\1***", redacted)
    return redacted


def sqlite_integrity_ok(path: str | Path) -> bool:
    """Valida PRAGMA integrity_check == 'ok' em modo somente leitura."""
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return bool(row and row[0] == "ok")


def sqlite_user_tables(path: str | Path) -> set[str]:
    """Retorna o conjunto de tabelas definidas pela aplicação no arquivo SQLite."""
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return {str(r[0]) for r in rows}


def sqlite_is_forward_compatible(
    path: str | Path,
    required_tables: frozenset[str] = CORE_OPERATIONAL_TABLES,
) -> bool:
    """Valida integridade física e presença das tabelas operacionais mínimas.

    Diferente da PR #37 (que exigia igualdade exata de DDL e travava o boot em upgrades
    do Store), aceita esquemas antigos íntegros contendo as tabelas base para que o Store
    aplique migrações forward-compatible (CREATE TABLE IF NOT EXISTS / ALTER TABLE) no boot.
    """
    if not sqlite_integrity_ok(path):
        return False
    tables = sqlite_user_tables(path)
    return required_tables.issubset(tables)


def preserve_local_file(path: Path) -> Path:
    """Preserva cópia bruta do SQLite local corrompido antes de substituí-lo."""
    fd, backup_name = tempfile.mkstemp(
        prefix=f"{path.name}.corrupt-", suffix=".sqlite3", dir=str(path.parent)
    )
    os.close(fd)
    backup = Path(backup_name)
    try:
        shutil.copy2(path, backup)
        return backup
    except Exception:
        backup.unlink(missing_ok=True)
        raise


def _default_connector(dsn: str, connect_timeout: int) -> Any:
    from .collection_gate import SourceCategory, get_gate

    get_gate().require_operation(
        SourceCategory.PERSISTENCE_EXTERNAL,
        "neon_postgres",
        "psycopg_connect",
        "neon_persistence_guard._default_connector",
    )
    import psycopg  # Importação tardia: não altera backend/requirements.txt

    return psycopg.connect(dsn, connect_timeout=connect_timeout)


def connect_with_retry(
    dsn: str,
    *,
    connector: Callable[[str, int], Any] | None = None,
    connect_timeout: int = DEFAULT_CONNECT_TIMEOUT_S,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_backoff_s: float = DEFAULT_BASE_BACKOFF_S,
    max_backoff_s: float = MAX_BACKOFF_S,
    max_total_backoff_s: float = MAX_TOTAL_BACKOFF_S,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    """Conecta ao Neon com SSL obrigatório e backoff exponencial estritamente limitado."""
    secure_dsn = enforce_sslmode_require(dsn)
    conn_fn = connector or _default_connector
    last_exc: Exception | None = None
    attempts = min(MAX_RETRIES_CAP, max(1, int(max_retries)))
    bounded_timeout = max(1, min(30, int(connect_timeout)))
    total_slept = 0.0
    for attempt in range(1, attempts + 1):
        try:
            return conn_fn(secure_dsn, bounded_timeout)
        except Exception as exc:
            last_exc = exc
            LOG.warning(
                "titan_event=neon_connect_retry attempt=%s/%s target=%s error_type=%s",
                attempt,
                attempts,
                sanitize_dsn(secure_dsn),
                type(exc).__name__,
            )
            if attempt < attempts and base_backoff_s > 0:
                planned = min(float(max_backoff_s), float(base_backoff_s) * (2 ** (attempt - 1)))
                remaining_budget = max(0.0, float(max_total_backoff_s) - total_slept)
                delay = min(planned, remaining_budget)
                if delay > 0:
                    sleep_fn(delay)
                    total_slept += delay
    assert last_exc is not None
    raise last_exc


def ensure_snapshot_schema(conn: Any) -> None:
    """Bootstrap DDL idempotente da tabela de snapshots no Neon."""
    conn.execute(SNAPSHOT_TABLE_DDL)


def save_snapshot_guarded(
    store: Any,
    *,
    database_url: str | None = None,
    keep: int = DEFAULT_SNAPSHOT_KEEP,
    connector: Callable[[str, int], Any] | None = None,
    metrics: SnapshotMetrics | None = None,
    connect_timeout: int = DEFAULT_CONNECT_TIMEOUT_S,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_backoff_s: float = DEFAULT_BASE_BACKOFF_S,
    max_backoff_s: float = MAX_BACKOFF_S,
    max_total_backoff_s: float = MAX_TOTAL_BACKOFF_S,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bool:
    """Gera backup SQLite consistente, valida integridade e publica no Neon com lock e confirmação."""
    tracker = metrics if metrics is not None else SnapshotMetrics()
    dsn = get_database_url(database_url)
    if not dsn:
        return False

    tracker.attempts += 1
    fd, sqlite_name = tempfile.mkstemp(prefix="titan-snapshot-", suffix=".sqlite3")
    os.close(fd)
    sqlite_path = Path(sqlite_name)
    gzip_path = sqlite_path.with_suffix(".sqlite3.gz")
    try:
        os.chmod(sqlite_path, 0o600)
        with store._lock:
            with sqlite3.connect(sqlite_path) as destination:
                store._conn.backup(destination)

        if not sqlite_is_forward_compatible(sqlite_path):
            raise sqlite3.DatabaseError("SQLite snapshot integrity/core-schema validation failed")

        digest = hashlib.sha256()
        raw_size = 0
        with sqlite_path.open("rb") as source, gzip_path.open("wb") as output:
            with gzip.GzipFile(fileobj=output, mode="wb", compresslevel=6, mtime=0) as compressor:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
                    raw_size += len(chunk)
                    compressor.write(chunk)

        payload = gzip_path.read_bytes()
        sha = digest.hexdigest()
        with connect_with_retry(
            dsn,
            connector=connector,
            connect_timeout=connect_timeout,
            max_retries=max_retries,
            base_backoff_s=base_backoff_s,
            max_backoff_s=max_backoff_s,
            max_total_backoff_s=max_total_backoff_s,
            sleep_fn=sleep_fn,
        ) as conn:
            ensure_snapshot_schema(conn)
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (SNAPSHOT_ADVISORY_LOCK_KEY,))
            conn.execute(
                "INSERT INTO titan_sqlite_snapshots (payload, sha256, uncompressed_bytes, app_commit) "
                "VALUES (%s, %s, %s, %s)",
                (payload, sha, raw_size, os.environ.get("RENDER_GIT_COMMIT", "dev")),
            )
            conn.execute(
                "DELETE FROM titan_sqlite_snapshots WHERE id NOT IN "
                "(SELECT id FROM titan_sqlite_snapshots ORDER BY id DESC LIMIT %s)",
                (max(1, int(keep)),),
            )
            # Confirmação explícita: o snapshot só é considerado válido após commit bem-sucedido.
            commit_fn = getattr(conn, "commit", None)
            if callable(commit_fn):
                commit_fn()

        now_ms = int(time.time() * 1000)
        tracker.successes += 1
        tracker.consecutive_failures = 0
        tracker.last_success_ms = now_ms
        tracker.last_error_type = None
        tracker.last_error_message = None
        tracker.last_compressed_bytes = len(payload)
        tracker.last_uncompressed_bytes = raw_size
        tracker.last_sha256 = sha
        return True
    except Exception as exc:
        tracker.failures += 1
        tracker.consecutive_failures += 1
        tracker.last_failure_ms = int(time.time() * 1000)
        tracker.last_error_type = type(exc).__name__
        tracker.last_error_message = redact_credentials(str(exc))[:240]
        LOG.error(
            "titan_event=neon_snapshot_failed error_type=%s target=%s",
            type(exc).__name__,
            sanitize_dsn(dsn),
        )
        return False
    finally:
        sqlite_path.unlink(missing_ok=True)
        gzip_path.unlink(missing_ok=True)


def restore_sqlite_guarded(
    path: str | Path,
    *,
    database_url: str | None = None,
    connector: Callable[[str, int], Any] | None = None,
    connect_timeout: int = DEFAULT_CONNECT_TIMEOUT_S,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_backoff_s: float = DEFAULT_BASE_BACKOFF_S,
    max_backoff_s: float = MAX_BACKOFF_S,
    max_total_backoff_s: float = MAX_TOTAL_BACKOFF_S,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bool:
    """Restaura snapshot íntegro e forward-compatible do Neon, preservando local corrompido."""
    target = Path(path)
    preserve_local = False

    if target.exists() and target.stat().st_size > 0:
        try:
            if sqlite_integrity_ok(target):
                tables = sqlite_user_tables(target)
                if not tables:
                    LOG.warning("titan_event=neon_restore_local_empty")
                elif CORE_OPERATIONAL_TABLES.issubset(tables):
                    return False
                else:
                    raise RuntimeError(
                        "SQLite local íntegro sem tabelas operacionais esperadas; arquivo preservado"
                    )
            else:
                preserve_local = True
        except sqlite3.DatabaseError:
            preserve_local = True

    dsn = get_database_url(database_url)
    if not dsn:
        if preserve_local:
            raise RuntimeError("SQLite local corrompido e DATABASE_URL ausente; boot bloqueado")
        return False

    with connect_with_retry(
        dsn,
        connector=connector,
        connect_timeout=connect_timeout,
        max_retries=max_retries,
        base_backoff_s=base_backoff_s,
        max_backoff_s=max_backoff_s,
        max_total_backoff_s=max_total_backoff_s,
        sleep_fn=sleep_fn,
    ) as conn:
        ensure_snapshot_schema(conn)
        rows = conn.execute(
            "SELECT payload, sha256, uncompressed_bytes FROM titan_sqlite_snapshots ORDER BY id DESC LIMIT 3"
        ).fetchall()

    if not rows:
        raise RuntimeError("Nenhum snapshot encontrado no Neon; inicialização bloqueada")

    target.parent.mkdir(parents=True, exist_ok=True)
    for row in rows:
        temp_path = None
        try:
            raw = gzip.decompress(bytes(row[0]))
            if len(raw) != int(row[2]) or hashlib.sha256(raw).hexdigest() != str(row[1]):
                raise ValueError("snapshot hash/size mismatch")
            fd, temp_name = tempfile.mkstemp(prefix="titan-restore-", suffix=".sqlite3", dir=str(target.parent))
            os.close(fd)
            temp_path = Path(temp_name)
            temp_path.write_bytes(raw)
            if not sqlite_is_forward_compatible(temp_path):
                raise ValueError("snapshot failed integrity or core-table validation")
            if preserve_local:
                preserve_local_file(target)
            os.replace(temp_path, target)
            return True
        except Exception:
            continue
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    raise RuntimeError("Todos os snapshots do Neon falharam na validação; inicialização bloqueada")


class NeonPersistenceLifecycle:
    """Integra o guard Neon ao ciclo de inicialização/encerramento sem comprometer o SQLite local."""

    def __init__(
        self,
        *,
        config: NeonPersistenceConfig | None = None,
        connector: Callable[[str, int], Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config or NeonPersistenceConfig()
        self.connector = connector
        self.sleep_fn = sleep_fn
        self.metrics = SnapshotMetrics()
        self.startup_status: str = "not_initialized"
        self.restored_from_neon: bool = False
        self.local_corrupt_preserved_path: str | None = None
        self.last_startup_error_type: str | None = None
        self.last_startup_error_message: str | None = None

    def current_dsn(self) -> str:
        return get_database_url(self.config.database_url)

    def is_enabled(self) -> bool:
        return bool(self.current_dsn())

    def bootstrap_restore(self, db_path: str | Path) -> dict[str, Any]:
        """Executa restauração opcional no boot sem nunca destruir o SQLite local ou travar o processo."""
        target = Path(db_path)
        dsn = self.current_dsn()

        local_exists = target.exists() and target.stat().st_size > 0
        local_healthy = False
        local_corrupt = False
        if local_exists:
            try:
                if sqlite_integrity_ok(target):
                    tables = sqlite_user_tables(target)
                    if CORE_OPERATIONAL_TABLES.issubset(tables):
                        local_healthy = True
                else:
                    local_corrupt = True
            except sqlite3.DatabaseError:
                local_corrupt = True

        if local_healthy:
            self.startup_status = "local_healthy_preserved"
            self.restored_from_neon = False
            return self.status()

        if not dsn:
            if local_corrupt:
                preserved = preserve_local_file(target)
                self.local_corrupt_preserved_path = str(preserved)
                self.startup_status = "local_corrupt_preserved_neon_disabled"
                self.metrics.warnings.append("local_corrupt_preserved_neon_disabled")
                LOG.error(
                    "titan_event=neon_bootstrap_local_corrupt_preserved neon_enabled=false backup=%s",
                    preserved.name,
                )
            else:
                self.startup_status = "disabled_local_only"
            return self.status()

        try:
            restored = restore_sqlite_guarded(
                target,
                database_url=dsn,
                connector=self.connector,
                connect_timeout=self.config.connect_timeout_s,
                max_retries=self.config.max_retries,
                base_backoff_s=self.config.base_backoff_s,
                max_backoff_s=self.config.max_backoff_s,
                max_total_backoff_s=self.config.max_total_backoff_s,
                sleep_fn=self.sleep_fn,
            )
            self.restored_from_neon = bool(restored)
            self.startup_status = "restored_from_neon" if restored else "local_healthy_preserved"
            return self.status()
        except Exception as exc:
            self.last_startup_error_type = type(exc).__name__
            self.last_startup_error_message = redact_credentials(str(exc))[:240]
            self.metrics.warnings.append(f"startup_fallback:{type(exc).__name__}")
            if local_corrupt and target.exists():
                preserved = preserve_local_file(target)
                self.local_corrupt_preserved_path = str(preserved)
                # Remove apenas após preservar cópia intacta para permitir boot limpo em WAL sem destruir evidência
                target.unlink(missing_ok=True)
                self.startup_status = "local_corrupt_preserved_neon_unavailable"
            else:
                self.startup_status = "degraded_local_fallback"
            LOG.warning(
                "titan_event=neon_bootstrap_fallback status=%s target=%s error_type=%s",
                self.startup_status,
                sanitize_dsn(dsn),
                type(exc).__name__,
            )
            return self.status()

    def snapshot_once(self, store: Any) -> bool:
        """Executa um snapshot consistente com telemetria estruturada."""
        return save_snapshot_guarded(
            store,
            database_url=self.config.database_url,
            keep=self.config.keep,
            connector=self.connector,
            metrics=self.metrics,
            connect_timeout=self.config.connect_timeout_s,
            max_retries=self.config.max_retries,
            base_backoff_s=self.config.base_backoff_s,
            max_backoff_s=self.config.max_backoff_s,
            max_total_backoff_s=self.config.max_total_backoff_s,
            sleep_fn=self.sleep_fn,
        )

    async def snapshot_loop(self, store: Any) -> None:
        """Loop periódico de snapshots com cancelamento limpo e tolerância a indisponibilidade do Neon."""
        interval = max(1.0, float(self.config.snapshot_interval_s))
        while True:
            await asyncio.sleep(interval)
            if not self.is_enabled():
                continue
            await asyncio.to_thread(self.snapshot_once, store)

    async def shutdown_snapshot(self, store: Any) -> bool:
        """Executa snapshot final no encerramento com limite estrito de tempo (não trava shutdown)."""
        if not self.is_enabled():
            return False
        timeout_s = max(0.5, float(self.config.shutdown_timeout_s))
        try:
            return await asyncio.wait_for(asyncio.to_thread(self.snapshot_once, store), timeout=timeout_s)
        except asyncio.TimeoutError:
            self.metrics.failures += 1
            self.metrics.consecutive_failures += 1
            self.metrics.last_failure_ms = int(time.time() * 1000)
            self.metrics.last_error_type = "TimeoutError"
            self.metrics.last_error_message = "shutdown snapshot timed out"
            self.metrics.warnings.append("shutdown_snapshot_timeout")
            LOG.warning("titan_event=neon_shutdown_snapshot_timeout timeout_s=%s", timeout_s)
            return False

    def status(self) -> dict[str, Any]:
        """Telemetria somente leitura, sem credenciais, com staging_validated=False explícito."""
        dsn = self.current_dsn()
        enabled = bool(dsn)
        return {
            "enabled": enabled,
            "mode": "neon_guarded_sqlite_wal" if enabled else "local_sqlite_wal_only",
            "target": sanitize_dsn(dsn) if enabled else None,
            "startup_status": self.startup_status,
            "restored_from_neon": self.restored_from_neon,
            "local_corrupt_preserved_path": self.local_corrupt_preserved_path,
            "last_startup_error_type": self.last_startup_error_type,
            "last_startup_error_message": self.last_startup_error_message,
            "staging_validated": False,
            "metrics": self.metrics.to_dict(),
        }
