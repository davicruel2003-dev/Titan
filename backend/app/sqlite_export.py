"""Exportação temporária e consistente do banco SQLite operacional."""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path


def create_sqlite_export(store) -> Path:
    """Cria uma cópia SQLite consistente sob o lock do Store e valida sua integridade.

    O chamador é responsável por remover o arquivo temporário após a resposta HTTP.
    """
    fd, name = tempfile.mkstemp(prefix="titan-export-", suffix=".sqlite3")
    Path(name).unlink(missing_ok=True)
    import os
    os.close(fd)
    export_path = Path(name)
    try:
        with store._lock:
            with sqlite3.connect(export_path) as destination:
                store._conn.backup(destination)
                result = destination.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise sqlite3.DatabaseError("SQLite export integrity_check failed")
        if not export_path.is_file() or export_path.stat().st_size == 0:
            raise sqlite3.DatabaseError("SQLite export is empty")
        return export_path
    except Exception:
        export_path.unlink(missing_ok=True)
        raise
