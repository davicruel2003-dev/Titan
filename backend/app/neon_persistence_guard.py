"""Hardened, forward-compatible Neon PostgreSQL snapshot guard for TITAN SQLite WAL.

Endereça as 7 lacunas técnicas identificadas na auditoria da PR #37 (sqlite_backup.py):
1. Bootstrap DDL idempotente (CREATE TABLE IF NOT EXISTS titan_sqlite_snapshots).
2. Validação de esquema forward-compatible (permite migrações futuras do Store em vez de
   travar o boot por igualdade estrita de DDL quando novas tabelas/índices são adicionados).
3. Retries limitados com backoff exponencial para cold starts do Neon Free.
4. Leitura dinâmica de DATABASE_URL, exigência de sslmode=require e sanitização de DSN em logs.
5. Lock distribuído (pg_advisory_lock) na escrita e poda de snapshots para evitar corrida entre instâncias.
6. Métricas estruturadas de sucesso/falha (SnapshotMetrics) em vez de falha silenciosa.
7. Preservação de arquivo SQLite local corrompido antes de substituição atômica (os.replace).

NOTA DE SEGURANÇA:
- Não altera credenciais, conexões ou infraestrutura de produção.
- Não exige alteração em backend/requirements.txt (importa psycopg apenas sob demanda quando habilitado).
- Mantém REAL_ORDERS=0, LIVE_EXECUTION=DISABLED e decisão operacional AGUARDAR intactos.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
import os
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

# Chave fixa determinística para pg_advisory_lock (namespace TITAN snapshot writer)
SNAPSHOT_ADVISORY_LOCK_KEY = 71740037
DEFAULT_SNAPSHOT_KEEP = 3
DEFAULT_CONNECT_TIMEOUT_S = 10
DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_BACKOFF_S = 0.5

# Tabelas mínimas que caracterizam um banco operacional válido do TITAN
CORE_OPERATIONAL_TABLES: frozenset[str] = frozenset({"candles"})


@dataclass
class SnapshotMetrics:
    """Telemetria estruturada do ciclo de persistência remota."""

    attempts: int = 0
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    last_success_ms: int | None = None
    last_failure_ms: int | None = None
    last_error_type: str | None = None
    last_compressed_bytes: int = 0
    last_uncompressed_bytes: int = 0
    last_sha256: str | None = None
    warnings: list[str] = field(default_factory=list)


def get_database_url(explicit_url: str | None = None) -> str:
    """Lê DATABASE_URL dinamicamente (nunca congelada no tempo de importação)."""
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
    import psycopg  # Importação tardia: não altera backend/requirements.txt

    return psycopg.connect(dsn, connect_timeout=connect_timeout)


def connect_with_retry(
    dsn: str,
    *,
    connector: Callable[[str, int], Any] | None = None,
    connect_timeout: int = DEFAULT_CONNECT_TIMEOUT_S,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_backoff_s: float = DEFAULT_BASE_BACKOFF_S,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    """Conecta ao Neon com SSL obrigatório e backoff exponencial para cold starts."""
    secure_dsn = enforce_sslmode_require(dsn)
    conn_fn = connector or _default_connector
    last_exc: Exception | None = None
    attempts = max(1, int(max_retries))
    for attempt in range(1, attempts + 1):
        try:
            return conn_fn(secure_dsn, connect_timeout)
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
                sleep_fn(base_backoff_s * (2 ** (attempt - 1)))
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
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_backoff_s: float = DEFAULT_BASE_BACKOFF_S,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bool:
    """Gera backup SQLite consistente, valida integridade e publica no Neon com lock distribuído."""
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
            max_retries=max_retries,
            base_backoff_s=base_backoff_s,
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

        now_ms = int(time.time() * 1000)
        tracker.successes += 1
        tracker.consecutive_failures = 0
        tracker.last_success_ms = now_ms
        tracker.last_error_type = None
        tracker.last_compressed_bytes = len(payload)
        tracker.last_uncompressed_bytes = raw_size
        tracker.last_sha256 = sha
        return True
    except Exception as exc:
        tracker.failures += 1
        tracker.consecutive_failures += 1
        tracker.last_failure_ms = int(time.time() * 1000)
        tracker.last_error_type = type(exc).__name__
        LOG.error("titan_event=neon_snapshot_failed error_type=%s", type(exc).__name__)
        return False
    finally:
        sqlite_path.unlink(missing_ok=True)
        gzip_path.unlink(missing_ok=True)


def restore_sqlite_guarded(
    path: str | Path,
    *,
    database_url: str | None = None,
    connector: Callable[[str, int], Any] | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    base_backoff_s: float = DEFAULT_BASE_BACKOFF_S,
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
        max_retries=max_retries,
        base_backoff_s=base_backoff_s,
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
