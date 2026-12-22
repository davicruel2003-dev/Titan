"""Snapshots compactados do SQLite para recuperação no Neon PostgreSQL.

O SQLite continua sendo o armazenamento operacional local. O Neon mantém cópias
íntegras e verificadas para restaurar o arquivo após perda do filesystem efêmero.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import logging
import os
import sqlite3
import tempfile
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg

LOG = logging.getLogger("titan.persistence")
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
SNAPSHOT_INTERVAL_S = 900
SNAPSHOT_KEEP = 3
def _schema_signature(conn: sqlite3.Connection) -> tuple[tuple[str, str, str, str | None], ...]:
    """Captura o DDL completo de tabelas e índices definidos pela aplicação."""
    rows = conn.execute(
        """SELECT type, name, tbl_name, sql
           FROM sqlite_master
           WHERE type IN ('table', 'index')
             AND name NOT LIKE 'sqlite_%'
           ORDER BY type, name"""
    ).fetchall()
    return tuple((str(row[0]), str(row[1]), str(row[2]), row[3]) for row in rows)


def _expected_schema_signature() -> tuple[tuple[str, str, str, str | None], ...]:
    """Obtém o esquema canônico executando as migrações atuais do Store em DB temporário."""
    from .store import Store

    with TemporaryDirectory(prefix="titan-schema-") as directory:
        store = Store(Path(directory) / "expected.sqlite3")
        try:
            return _schema_signature(store._conn)
        finally:
            store.close()


def _sqlite_is_usable(path: str | Path) -> bool:
    """Valida integridade física e igualdade do esquema com o Store desta versão."""
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            return False
        return _schema_signature(conn) == _expected_schema_signature()


def _sqlite_integrity_ok(path: str | Path) -> bool:
    """Distingue um SQLite íntegro com esquema incompatível de um arquivo corrompido."""
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        return bool(integrity and integrity[0] == "ok")


def _sqlite_is_empty(path: str | Path) -> bool:
    """Reconhece somente um arquivo SQLite íntegro sem tabelas de aplicação."""
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            return False
        tables = conn.execute(
            """SELECT COUNT(*) FROM sqlite_master
               WHERE type='table' AND name NOT LIKE 'sqlite_%'"""
        ).fetchone()
        return bool(tables and int(tables[0]) == 0)


def _preserve_local_file(path: Path) -> Path:
    """Preserva uma cópia bruta do SQLite local antes de substituí-lo por recuperação."""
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


def restore_sqlite(path: str | Path) -> bool:
    """Restaura um snapshot válido; nunca permite iniciar com banco vazio após perda local."""
    target = Path(path)
    preserve_local_before_restore = False
    if target.exists() and target.stat().st_size > 0:
        try:
            if _sqlite_integrity_ok(target):
                if _sqlite_is_empty(target):
                    LOG.warning("titan_event=persistence_local_empty")
                elif _sqlite_is_usable(target):
                    return False
                else:
                    # Um banco íntegro com esquema diferente pode conter dados únicos.
                    # Não o substituir automaticamente por um snapshot potencialmente antigo.
                    LOG.error("titan_event=persistence_local_schema_incompatible")
                    raise RuntimeError(
                        "SQLite local íntegro, mas com esquema incompatível; arquivo preservado e inicialização bloqueada"
                    )
            LOG.error("titan_event=persistence_local_integrity_failed")
            preserve_local_before_restore = True
        except sqlite3.DatabaseError as exc:
            LOG.warning("titan_event=persistence_local_unreadable error_type=%s", type(exc).__name__)
            preserve_local_before_restore = True

    if not DATABASE_URL:
        if target.exists() and target.stat().st_size > 0:
            try:
                if _sqlite_is_empty(target):
                    # Arquivo SQLite vazio, sem tabelas nem dados: bootstrap seguro.
                    return False
            except sqlite3.DatabaseError:
                pass
            raise RuntimeError("SQLite local inválido e DATABASE_URL não configurada; inicialização bloqueada")
        # Primeiro boot sem arquivo ou com arquivo vazio: permite criar um banco novo.
        return False

    try:
        with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
            rows = conn.execute(
                "SELECT payload, sha256, uncompressed_bytes FROM titan_sqlite_snapshots ORDER BY id DESC LIMIT 3"
            ).fetchall()
    except Exception as exc:
        LOG.exception("titan_event=persistence_restore_error error_type=%s", type(exc).__name__)
        raise RuntimeError("Não foi possível consultar o Neon; inicialização bloqueada para proteger os dados") from exc

    if not rows:
        LOG.error("titan_event=persistence_restore_empty")
        raise RuntimeError("SQLite local ausente/inválido e nenhum snapshot no Neon; inicialização bloqueada")

    target.parent.mkdir(parents=True, exist_ok=True)
    for index, row in enumerate(rows):
        temp_path = None
        try:
            compressed = bytes(row[0])
            raw = gzip.decompress(compressed)
            if len(raw) != int(row[2]) or hashlib.sha256(raw).hexdigest() != row[1]:
                raise ValueError("snapshot hash/size mismatch")

            fd, temp_name = tempfile.mkstemp(prefix="titan-restore-", suffix=".sqlite3", dir=str(target.parent))
            os.close(fd)
            temp_path = Path(temp_name)
            temp_path.write_bytes(raw)
            if not _sqlite_is_usable(temp_path):
                raise ValueError("SQLite integrity/schema validation failed")
            if preserve_local_before_restore:
                # O snapshot validado não elimina a única cópia local potencialmente
                # recuperável: preserva os bytes originais para análise/salvamento.
                preserved = _preserve_local_file(target)
                LOG.warning("titan_event=persistence_local_corrupt_copy_preserved path=%s", preserved.name)
            os.replace(temp_path, target)
            LOG.info("titan_event=persistence_restored bytes=%s snapshot_age_rank=%s", len(raw), index + 1)
            return True
        except Exception as exc:
            LOG.warning("titan_event=persistence_snapshot_rejected rank=%s error_type=%s", index + 1, type(exc).__name__)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    LOG.error("titan_event=persistence_restore_exhausted snapshots=%s", len(rows))
    raise RuntimeError("Todos os snapshots do Neon falharam na validação; inicialização bloqueada")


def save_snapshot(store) -> bool:
    """Faz backup SQLite consistente e publica um snapshot comprimido no Neon."""
    if not DATABASE_URL:
        return False

    fd, sqlite_name = tempfile.mkstemp(prefix="titan-snapshot-", suffix=".sqlite3")
    os.close(fd)
    sqlite_path = Path(sqlite_name)
    gzip_path = sqlite_path.with_suffix(".sqlite3.gz")
    try:
        # Usa o lock do Store para serializar o backup com as gravações locais.
        with store._lock:
            with sqlite3.connect(sqlite_path) as destination:
                store._conn.backup(destination)

        # Não publicar uma cópia apenas porque a API backup terminou:
        # validar integridade física e esquema antes de calcular/enviar o snapshot.
        if not _sqlite_is_usable(sqlite_path):
            raise sqlite3.DatabaseError("SQLite snapshot integrity/schema validation failed")

        digest = hashlib.sha256()
        raw_size = 0
        with sqlite_path.open("rb") as source, gzip_path.open("wb") as output:
            with gzip.GzipFile(fileobj=output, mode="wb", compresslevel=6, mtime=0) as compressor:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
                    raw_size += len(chunk)
                    compressor.write(chunk)

        payload = gzip_path.read_bytes()
        with psycopg.connect(DATABASE_URL, connect_timeout=10) as conn:
            conn.execute(
                "INSERT INTO titan_sqlite_snapshots (payload, sha256, uncompressed_bytes, app_commit) VALUES (%s, %s, %s, %s)",
                (payload, digest.hexdigest(), raw_size, os.environ.get("RENDER_GIT_COMMIT", "dev")),
            )
            conn.execute(
                "DELETE FROM titan_sqlite_snapshots WHERE id NOT IN "
                "(SELECT id FROM titan_sqlite_snapshots ORDER BY id DESC LIMIT %s)",
                (SNAPSHOT_KEEP,),
            )
        LOG.info(
            "titan_event=persistence_snapshot_saved compressed_bytes=%s uncompressed_bytes=%s",
            len(payload), raw_size,
        )
        return True
    except Exception as exc:
        LOG.exception("titan_event=persistence_snapshot_error error_type=%s", type(exc).__name__)
        return False
    finally:
        sqlite_path.unlink(missing_ok=True)
        gzip_path.unlink(missing_ok=True)


async def snapshot_loop(store) -> None:
    """Grava snapshots a cada 15 minutos; no shutdown, o lifespan tenta um último."""
    if not DATABASE_URL:
        return
    await asyncio.to_thread(save_snapshot, store)
    while True:
        await asyncio.sleep(SNAPSHOT_INTERVAL_S)
        await asyncio.to_thread(save_snapshot, store)
