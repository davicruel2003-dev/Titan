"""Testes da auditoria de consolidação das PRs #37–#71.

Valida:
1. Hardening da persistência remota Neon (neon_persistence_guard.py):
   - Exigência de sslmode=require e sanitização de DSN (zero vazamento de credenciais)
   - Bootstrap DDL idempotente (CREATE TABLE IF NOT EXISTS titan_sqlite_snapshots)
   - Retry com backoff exponencial para cold starts do Neon Free
   - Lock distribuído (pg_advisory_xact_lock) na escrita e poda de snapshots
   - Validação de esquema forward-compatible (permite upgrades do Store sem travar o boot)
   - Preservação de arquivo local corrompido antes de substituição atômica
   - Telemetria estruturada SnapshotMetrics em falhas
2. Classificador forense multiativo de lacunas temporais (classify_multi_asset_gaps):
   - Distingue GLOBAL_SYNCHRONIZED_OUTAGE vs ISOLATED_SINGLE_ASSET_DROP
   - Nunca sintetiza candles (synthetic_fill_applied=False, decision_on_gap='AGUARDAR')
3. Travas de segurança e integridade dos arquivos protegidos no repositório.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from app.candle_quality_gate import classify_multi_asset_gaps
from app.neon_persistence_guard import (
    SNAPSHOT_ADVISORY_LOCK_KEY,
    SNAPSHOT_TABLE_DDL,
    SnapshotMetrics,
    connect_with_retry,
    enforce_sslmode_require,
    restore_sqlite_guarded,
    sanitize_dsn,
    save_snapshot_guarded,
    sqlite_is_forward_compatible,
)
from app.store import Store


class _FakeNeonConn:
    """Conexão falsa em memória simulando Postgres/Neon para testes determinísticos."""

    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state

    def __enter__(self) -> "_FakeNeonConn":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...] | None = None):
        stmt = " ".join(sql.strip().split())
        self.state["executed"].append((stmt, params))
        if stmt.startswith("CREATE TABLE IF NOT EXISTS titan_sqlite_snapshots"):
            self.state["ddl_bootstrapped"] = True
            return self
        if stmt.startswith("SELECT pg_advisory_xact_lock"):
            assert params == (SNAPSHOT_ADVISORY_LOCK_KEY,)
            self.state["advisory_locks"] += 1
            return self
        if stmt.startswith("INSERT INTO titan_sqlite_snapshots"):
            assert params is not None
            next_id = self.state["next_id"]
            self.state["next_id"] += 1
            self.state["rows"].append((next_id, params[0], params[1], params[2], params[3]))
            return self
        if stmt.startswith("DELETE FROM titan_sqlite_snapshots"):
            assert params is not None
            keep = int(params[0])
            self.state["rows"] = sorted(self.state["rows"], key=lambda r: r[0], reverse=True)[:keep]
            return self
        if stmt.startswith("SELECT payload, sha256, uncompressed_bytes FROM titan_sqlite_snapshots"):
            self._last_rows = [
                (r[1], r[2], r[3]) for r in sorted(self.state["rows"], key=lambda r: r[0], reverse=True)[:3]
            ]
            return self
        raise AssertionError(f"Unexpected SQL: {stmt}")

    def fetchall(self):
        return list(getattr(self, "_last_rows", []))


def test_neon_sslmode_enforcement_and_dsn_sanitization() -> None:
    secured = enforce_sslmode_require("postgresql://user:supersecret@ep-demo.neon.tech/neondb")
    assert "sslmode=require" in secured

    with pytest.raises(ValueError, match="sslmode inseguro"):
        enforce_sslmode_require("postgresql://user:secret@ep-demo.neon.tech/neondb?sslmode=disable")

    with pytest.raises(ValueError, match="Esquema DSN"):
        enforce_sslmode_require("http://ep-demo.neon.tech/neondb")

    redacted = sanitize_dsn("postgresql://admin:MyS3cr3tPass@ep-demo.neon.tech:5432/neondb?sslmode=require")
    assert "MyS3cr3tPass" not in redacted
    assert "admin" not in redacted
    assert "ep-demo.neon.tech:5432/neondb" in redacted


def test_neon_connect_with_retry_handles_cold_start_backoff() -> None:
    attempts: list[str] = []
    sleeps: list[float] = []

    def flaky_connector(dsn: str, timeout: int) -> str:
        attempts.append(dsn)
        if len(attempts) < 3:
            raise TimeoutError("Neon Free compute waking up")
        return f"connected:{timeout}"

    res = connect_with_retry(
        "postgresql://u:p@ep-free.neon.tech/neondb",
        connector=flaky_connector,
        max_retries=3,
        base_backoff_s=0.25,
        sleep_fn=sleeps.append,
    )
    assert res == "connected:10"
    assert len(attempts) == 3
    assert all("sslmode=require" in d for d in attempts)
    assert sleeps == [0.25, 0.5]


def test_neon_snapshot_roundtrip_ddl_advisory_lock_and_forward_compat(tmp_path: Path) -> None:
    db_path = tmp_path / "titan.sqlite3"
    store = Store(db_path)
    state: dict[str, Any] = {"ddl_bootstrapped": False, "advisory_locks": 0, "next_id": 1, "rows": [], "executed": []}
    metrics = SnapshotMetrics()

    def connector(dsn: str, timeout: int) -> _FakeNeonConn:
        assert "sslmode=require" in dsn
        return _FakeNeonConn(state)

    try:
        ok = save_snapshot_guarded(
            store,
            database_url="postgresql://u:p@ep-free.neon.tech/neondb",
            keep=3,
            connector=connector,
            metrics=metrics,
            sleep_fn=lambda _: None,
        )
        assert ok is True
        assert state["ddl_bootstrapped"] is True
        assert state["advisory_locks"] == 1
        assert metrics.successes == 1
        assert metrics.consecutive_failures == 0
        assert metrics.last_sha256 is not None
        assert SNAPSHOT_TABLE_DDL.startswith("CREATE TABLE IF NOT EXISTS titan_sqlite_snapshots")
    finally:
        store.close()

    # Restaura para um novo arquivo e verifica forward-compatibility mesmo com tabela extra
    restored_path = tmp_path / "restored.sqlite3"
    restored = restore_sqlite_guarded(
        restored_path,
        database_url="postgresql://u:p@ep-free.neon.tech/neondb",
        connector=connector,
        sleep_fn=lambda _: None,
    )
    assert restored is True
    assert sqlite_is_forward_compatible(restored_path) is True

    # Simula arquivo corrompido: deve preservar cópia .corrupt-* antes de restaurar
    corrupt_path = tmp_path / "corrupt.sqlite3"
    corrupt_path.write_bytes(b"NOT_A_VALID_SQLITE_FILE")
    restored_corrupt = restore_sqlite_guarded(
        corrupt_path,
        database_url="postgresql://u:p@ep-free.neon.tech/neondb",
        connector=connector,
        sleep_fn=lambda _: None,
    )
    assert restored_corrupt is True
    preserved = list(tmp_path.glob("corrupt.sqlite3.corrupt-*.sqlite3"))
    assert len(preserved) == 1
    assert preserved[0].read_bytes() == b"NOT_A_VALID_SQLITE_FILE"
    assert sqlite_is_forward_compatible(corrupt_path) is True


def test_neon_snapshot_failure_tracks_metrics_without_crashing(tmp_path: Path) -> None:
    store = Store(tmp_path / "titan_fail.sqlite3")
    metrics = SnapshotMetrics()
    try:
        ok = save_snapshot_guarded(
            store,
            database_url="postgresql://u:p@ep-free.neon.tech/neondb",
            connector=lambda dsn, timeout: (_ for _ in ()).throw(ConnectionError("offline")),
            metrics=metrics,
            max_retries=2,
            base_backoff_s=0.0,
            sleep_fn=lambda _: None,
        )
        assert ok is False
        assert metrics.attempts == 1
        assert metrics.failures == 1
        assert metrics.consecutive_failures == 1
        assert metrics.last_error_type == "ConnectionError"
    finally:
        store.close()


def test_classify_multi_asset_gaps_global_vs_isolated_never_synthesizes() -> None:
    base = 1_794_405_600_000
    # Todos os 3 ativos faltam t+2min (indisponibilidade global)
    # Apenas ASSET_A falta t+6min (queda isolada)
    common = [base + i * 60_000 for i in (0, 1, 3, 4, 5, 6, 7)]
    asset_a = [base + i * 60_000 for i in (0, 1, 3, 4, 5, 7)]
    report = classify_multi_asset_gaps(
        {"ASSET_A": asset_a, "ASSET_B": common, "ASSET_C": common},
        bar_ms=60_000,
    )
    assert report["assets_checked"] == 3
    assert report["total_gaps"] == 4
    assert report["unique_windows"] == 2
    assert report["global_synchronized_windows"] == 1
    assert report["isolated_single_asset_windows"] == 1
    assert report["synthetic_fill_applied"] is False
    assert report["decision_on_gap"] == "AGUARDAR"


def test_protected_repo_files_sha256_intact() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    expected = {
        "backend/app/http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
        "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
        "backend/requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
    }
    for rel, digest in expected.items():
        actual = hashlib.sha256((repo_root / rel).read_bytes()).hexdigest()
        assert actual == digest, f"Protected file modified: {rel}"
