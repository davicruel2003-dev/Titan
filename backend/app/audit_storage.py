"""Compacta somente auditorias repetidas de conflitos de candles, sem perder conteudo."""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger("titan.audit_storage")
MIN_AUDIT_ROWS = 50_000
MARGIN = 1024 * 1024


def conflict_key(payload: dict[str, Any]) -> str:
    stable = {k: v for k, v in payload.items() if k != "incoming_received_at_ms"}
    return json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _paths(path: Path) -> dict[str, Path]:
    return {
        "staged": Path(str(path) + ".compact-new"),
        "recovery": Path(str(path) + ".compact-recovery.gz"),
        "marker": Path(str(path) + ".compact-marker"),
        "old": Path(str(path) + ".precompact"),
    }


def _sync_file(path: Path) -> None:
    with open(path, "rb") as f:
        os.fsync(f.fileno())


def _sync_dir(path: Path) -> None:
    fd = os.open(str(path.parent), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _remove(*paths: Path) -> None:
    for p in paths:
        try:
            p.unlink()
        except FileNotFoundError:
            pass


def _remove_sidecars(path: Path) -> None:
    _remove(Path(str(path) + "-wal"), Path(str(path) + "-shm"))


def _copy(src: Path, dst: Path, compressed: bool = False) -> None:
    with open(src, "rb") as a, open(dst, "wb") as b:
        if compressed:
            with gzip.GzipFile(fileobj=a, mode="rb") as z:
                shutil.copyfileobj(z, b, 1024 * 1024)
        else:
            shutil.copyfileobj(a, b, 1024 * 1024)
        b.flush()
        os.fsync(b.fileno())
    os.chmod(dst, 0o600)


def recover_interrupted(path: str | Path) -> None:
    """Retoma uma troca de baixo espaco interrompida antes de qualquer abertura do banco."""
    path = Path(path)
    p = _paths(path)
    if not p["marker"].exists():
        return
    marker = json.loads(p["marker"].read_text())
    expected = marker["sha256"]
    if path.exists() and not p["old"].exists() and _sha(path) == expected:
        _remove(p["marker"], p["recovery"], p["staged"])
        _sync_dir(path)
        return

    # Confirma a copia de recuperacao antes de remover o original.
    _remove(p["staged"])
    h = hashlib.sha256()
    with gzip.open(p["recovery"], "rb") as z:
        for chunk in iter(lambda: z.read(1024 * 1024), b""):
            h.update(chunk)
    if h.hexdigest() != expected:
        raise RuntimeError("copia de recuperacao da compactacao invalida")

    if path.exists():
        if p["old"].exists():
            raise RuntimeError("estado inesperado na recuperacao da compactacao")
        os.replace(path, p["old"])
        _sync_dir(path)
    _remove_sidecars(path)
    _remove(p["old"])
    _sync_dir(path)
    _copy(p["recovery"], path, compressed=True)
    if _sha(path) != expected:
        raise RuntimeError("banco restaurado diverge da copia compactada")
    _sync_dir(path)
    _remove(p["marker"])
    _sync_dir(path)
    _remove(p["recovery"])


def _digest(rows: Iterable[Any]) -> tuple[int, str]:
    h = hashlib.sha256()
    n = 0
    for row in rows:
        values = [("blob", v.hex()) if isinstance(v, bytes) else v for v in row]
        h.update(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode())
        h.update(b"\n")
        n += 1
    return n, h.hexdigest()


def _write_varint(out: bytearray, value: int) -> None:
    n = (value << 1) if value >= 0 else ((-value) << 1) - 1
    while n >= 128:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)


def _encode_repeats(chunk: list[list[int]]) -> bytes:
    out = bytearray()
    previous = [0, 0, 0, 0]
    for row in chunk:
        for i, value in enumerate(row):
            _write_varint(out, value - previous[i])
        previous = row
    return zlib.compress(bytes(out), 6)


def _archive_rows(conn: sqlite3.Connection):
    originals = {
        int(r[0]): r[1]
        for r in conn.execute("SELECT id,payload_json FROM audit WHERE kind='candle_content_conflict'")
    }
    for (data,) in conn.execute("SELECT data FROM audit_conflict_repeat_archive ORDER BY id"):
        raw = zlib.decompress(data)
        pos = 0

        def read_varint() -> int:
            nonlocal pos
            n = 0
            shift = 0
            while True:
                b = raw[pos]
                pos += 1
                n |= (b & 127) << shift
                if not b & 128:
                    break
                shift += 7
            return (n >> 1) if not (n & 1) else -((n + 1) >> 1)

        previous = [0, 0, 0, 0]
        while pos < len(raw):
            current = [previous[i] + read_varint() for i in range(4)]
            previous = current
            audit_id, first_id, ts_ms, received = current
            payload = json.loads(originals[first_id])
            payload["incoming_received_at_ms"] = received
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            yield (audit_id, ts_ms, "candle_content_conflict", encoded)


def compact_conflict_audit(path: str | Path, *, min_audit_rows: int = MIN_AUDIT_ROWS) -> dict[str, Any]:
    path = Path(path)
    recover_interrupted(path)
    if not path.exists():
        return {"status": "missing"}
    p = _paths(path)

    src = sqlite3.connect(path, timeout=5)
    try:
        has = src.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit'"
        ).fetchone()
        if not has:
            return {"status": "not_needed"}
        # MAX(id) evita contar centenas de milhares de linhas em reinicios posteriores.
        done = src.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_conflict_repeat_archive'"
        ).fetchone()
        count = int(src.execute(
            "SELECT COUNT(*) FROM audit WHERE kind='candle_content_conflict'"
        ).fetchone()[0]) if not done else 0
        if done or count < min_audit_rows:
            return {"status": "not_needed"}

        checkpoint = src.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if checkpoint and int(checkpoint[0]) != 0:
            raise RuntimeError("nao foi possivel consolidar o WAL antes da compactacao")
    finally:
        src.close()

    before = path.stat().st_size
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="titan-compact-") as td:
        compact = Path(td) / "compact.sqlite3"
        src = sqlite3.connect(path, timeout=5)
        dst = sqlite3.connect(compact)
        try:
            src.execute("BEGIN")
            schema = src.execute(
                """SELECT type,name,tbl_name,sql FROM sqlite_master
                   WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'
                   ORDER BY CASE type WHEN 'table' THEN 0 ELSE 1 END, rowid"""
            ).fetchall()
            if any(typ == "table" and sql.upper().startswith("CREATE VIRTUAL") for typ, _, _, sql in schema):
                raise RuntimeError("tabela virtual nao suportada pela compactacao")
            dst.execute("PRAGMA journal_mode=DELETE")
            for typ, name, _, sql in schema:
                if typ == "table":
                    dst.execute(sql)
            dst.execute(
                """CREATE TABLE audit_conflict_repeat_archive (
                       id INTEGER PRIMARY KEY,
                       repeats INTEGER NOT NULL,
                       data BLOB NOT NULL
                   )"""
            )
            tables = [name for typ, name, _, _ in schema if typ == "table"]
            for table in tables:
                if table == "audit":
                    continue
                columns = [r[1] for r in src.execute(f"PRAGMA table_info({_q(table)})")]
                cols = ",".join(_q(c) for c in columns)
                dst.executemany(
                    f"INSERT INTO {_q(table)} ({cols}) VALUES ({','.join('?' for _ in columns)})",
                    src.execute(f"SELECT {cols} FROM {_q(table)}"),
                )

            seen: dict[str, int] = {}
            repeats = 0
            retained = 0
            original = 0
            chunk: list[list[int]] = []
            chunk_id = 0

            def flush() -> None:
                nonlocal chunk_id
                if chunk:
                    chunk_id += 1
                    dst.execute(
                        "INSERT INTO audit_conflict_repeat_archive (id,repeats,data) VALUES (?,?,?)",
                        (chunk_id, len(chunk), _encode_repeats(chunk)),
                    )
                    chunk.clear()

            for row in src.execute("SELECT id,ts_ms,kind,payload_json FROM audit ORDER BY id"):
                original += 1
                if row[2] == "candle_content_conflict":
                    payload = json.loads(row[3])
                    key = conflict_key(payload)
                    if key in seen:
                        repeats += 1
                        chunk.append([int(row[0]), seen[key], int(row[1]), int(payload["incoming_received_at_ms"])])
                        if len(chunk) >= 2000:
                            flush()
                        continue
                    seen[key] = int(row[0])
                dst.execute("INSERT INTO audit (id,ts_ms,kind,payload_json) VALUES (?,?,?,?)", row)
                retained += 1
            flush()

            if src.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone():
                dst.execute("DELETE FROM sqlite_sequence")
                dst.executemany(
                    "INSERT INTO sqlite_sequence(name,seq) VALUES (?,?)",
                    src.execute("SELECT name,seq FROM sqlite_sequence").fetchall(),
                )
            for typ, _, _, sql in schema:
                if typ != "table":
                    dst.execute(sql)
            for pragma in ("user_version", "application_id"):
                value = int(src.execute(f"PRAGMA {pragma}").fetchone()[0])
                dst.execute(f"PRAGMA {pragma}={value}")
            dst.commit()

            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("falha de integridade no banco compactado")
            for table in tables + ["sqlite_sequence"]:
                if table == "audit":
                    continue
                if table == "sqlite_sequence" and not src.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'"
                ).fetchone():
                    continue
                columns = [r[1] for r in src.execute(f"PRAGMA table_info({_q(table)})")]
                cols = ",".join(_q(c) for c in columns)
                order = ",".join(str(i + 1) for i in range(len(columns)))
                query = f"SELECT {cols} FROM {_q(table)} ORDER BY {order}"
                if _digest(src.execute(query)) != _digest(dst.execute(query)):
                    raise RuntimeError(f"dados divergentes apos compactacao: {table}")

            # Reconstrucao integral da auditoria, incluindo cada repeticao original.
            import heapq
            merged = heapq.merge(
                (tuple(r) for r in dst.execute("SELECT id,ts_ms,kind,payload_json FROM audit ORDER BY id")),
                _archive_rows(dst),
                key=lambda r: r[0],
            )
            if _digest(src.execute("SELECT id,ts_ms,kind,payload_json FROM audit ORDER BY id")) != _digest(merged):
                raise RuntimeError("auditoria divergente apos compactacao")
            src.rollback()
        finally:
            dst.close()
            src.close()

        after = compact.stat().st_size
        compacted_hash = _sha(compact)
        _remove(p["staged"])
        free = shutil.disk_usage(path.parent).free
        mode = "atomic"
        try:
            if free >= after + MARGIN:
                _copy(compact, p["staged"])
                if _sha(p["staged"]) != compacted_hash:
                    raise RuntimeError("copia compactada divergente")
                wal = Path(str(path) + "-wal")
                if wal.exists() and wal.stat().st_size > 0:
                    # Uma conexao de leitura pode abrir WAL; confirma novamente.
                    c = sqlite3.connect(path, timeout=5)
                    try:
                        result = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                    finally:
                        c.close()
                    if result and int(result[0]) != 0:
                        raise RuntimeError("WAL ocupado antes da troca")
                    if wal.exists() and wal.stat().st_size > 0:
                        raise RuntimeError("WAL nao consolidado antes da troca")
                _remove_sidecars(path)
                os.replace(p["staged"], path)
                _sync_dir(path)
            else:
                mode = "compressed_recovery"
                _remove(p["recovery"])
                with open(compact, "rb") as a, open(p["recovery"], "wb") as raw:
                    with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=6) as z:
                        shutil.copyfileobj(a, z, 1024 * 1024)
                    raw.flush()
                    os.fsync(raw.fileno())
                wal = Path(str(path) + "-wal")
                if wal.exists() and wal.stat().st_size > 0:
                    raise RuntimeError("WAL nao consolidado antes da troca")
                with open(p["marker"], "w") as f:
                    json.dump({"sha256": compacted_hash}, f)
                    f.flush()
                    os.fsync(f.fileno())
                _sync_dir(path)
                recover_interrupted(path)
        except Exception:
            if not p["marker"].exists():
                _remove(p["staged"], p["recovery"])
            raise

    result = {
        "status": "compacted",
        "mode": mode,
        "before_bytes": before,
        "after_bytes": path.stat().st_size,
        "audit_rows": original,
        "retained_audit_rows": retained,
        "archived_repeated_conflicts": repeats,
        "distinct_conflicts": len(seen),
        "seconds": round(time.time() - started, 2),
    }
    return result
