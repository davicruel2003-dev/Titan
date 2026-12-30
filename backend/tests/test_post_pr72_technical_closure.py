"""Testes de fechamento técnico pós-PR #72.

Valida integralmente:
1. Portabilidade seletiva da PR #38 em backend/app/service.py:
   - fetch_candles_windowed e candle_window_coverage em 1m/M1, 5m/M5, 15m/M15, 30m/M30 e 1h/H1
   - Paginação com limite seguro (max_windows), ordenação cronológica e deduplicação idempotente
   - Integridade OHLC (rejeição sem síntese), detecção de lacunas e continuidade entre janelas
   - Timeout e resposta incompleta (fail-closed -> AGUARDAR)
   - Compatibilidade direta com candle_quality_gate.py (evaluate_windowed_candle_coverage)
2. Integração arquitetural do neon_persistence_guard.py no ciclo de vida de backend/app/main.py:
   - Independência total do SQLite WAL local quando DATABASE_URL está ausente ou Neon está fora do ar
   - Retry/backoff estritamente limitados e shutdown com timeout (nunca bloqueia indefinidamente)
   - Confirmação explícita de commit (snapshot não confirmado nunca é considerado válido)
   - Preservação de arquivo SQLite local corrompido + restauração com verificação de integridade
   - Concorrência entre réplicas com pg_advisory_xact_lock
   - DDL idempotente e evolução de esquema forward-compatible
   - Leitura dinâmica de DATABASE_URL em runtime e redação total de credenciais em DSN e erros
3. Regressão, imports e travas de segurança (staging_validated=False, 3 hashes do repositório intactos).
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import pkgutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app as app_pkg
import app.main as main_module
import app.service as service_module
from app.candles import Candle
from app.neon_persistence_guard import (
    MAX_RETRIES_CAP,
    SNAPSHOT_ADVISORY_LOCK_KEY,
    NeonPersistenceConfig,
    NeonPersistenceLifecycle,
    SnapshotMetrics,
    connect_with_retry,
    redact_credentials,
    sanitize_dsn,
    save_snapshot_guarded,
)
from app.protocol import INTERVAL_MS
from app.store import Store


def _make_candle(
    open_time_ms: int,
    *,
    symbol: str = "BTCUSDT.OTC",
    interval: str = "1m",
    open_p: float = 100.0,
    high_p: float = 101.0,
    low_p: float = 99.0,
    close_p: float = 100.5,
    volume: float = 10.0,
    complete: bool = True,
    integrity_ok: bool = True,
    source: str = "REST_HISTORICAL",
) -> Candle:
    bar_ms = INTERVAL_MS[interval]
    return Candle(
        symbol=symbol,
        interval=interval,
        open_time_ms=open_time_ms,
        open=open_p,
        high=high_p,
        low=low_p,
        close=close_p,
        volume=volume,
        source=source,
        complete=complete,
        integrity_ok=integrity_ok,
        received_at_ms=open_time_ms + bar_ms + 1000,
    )


class _MockPostgresServer:
    """Servidor PostgreSQL/Neon simulado em memória com lock real de réplicas e commit explícito."""

    def __init__(self, *, fail_commit: bool = False) -> None:
        self.fail_commit = fail_commit
        self.ddl_count = 0
        self.lock_acquisitions = 0
        self.commits = 0
        self.rollbacks = 0
        self.next_id = 1
        self.rows: list[tuple[int, bytes, str, int, str]] = []
        self._replica_lock = threading.Lock()
        self.concurrent_overlap_detected = False
        self._active_writers = 0

    def connect(self, dsn: str, timeout: int) -> "_MockPostgresConn":
        assert "sslmode=require" in dsn
        assert timeout >= 1
        return _MockPostgresConn(self)


class _MockPostgresConn:
    def __init__(self, server: _MockPostgresServer) -> None:
        self.server = server
        self._holding_lock = False
        self._pending_rows: list[tuple[int, bytes, str, int, str]] | None = None
        self._last_rows: list[tuple[bytes, str, int]] = []

    def __enter__(self) -> "_MockPostgresConn":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            self.server.rollbacks += 1
            self._pending_rows = None
        if self._holding_lock:
            self.server._active_writers -= 1
            self._holding_lock = False
            self.server._replica_lock.release()

    def execute(self, sql: str, params: tuple[Any, ...] | None = None):
        stmt = " ".join(sql.strip().split())
        if stmt.startswith("CREATE TABLE IF NOT EXISTS titan_sqlite_snapshots"):
            self.server.ddl_count += 1
            return self
        if stmt.startswith("SELECT pg_advisory_xact_lock"):
            assert params == (SNAPSHOT_ADVISORY_LOCK_KEY,)
            self.server._replica_lock.acquire()
            self._holding_lock = True
            self.server.lock_acquisitions += 1
            self.server._active_writers += 1
            if self.server._active_writers > 1:
                self.server.concurrent_overlap_detected = True
            return self
        if stmt.startswith("INSERT INTO titan_sqlite_snapshots"):
            assert params is not None
            if self._pending_rows is None:
                self._pending_rows = list(self.server.rows)
            next_id = self.server.next_id
            self.server.next_id += 1
            self._pending_rows.append((next_id, params[0], params[1], params[2], params[3]))
            return self
        if stmt.startswith("DELETE FROM titan_sqlite_snapshots"):
            assert params is not None
            keep = int(params[0])
            base = self._pending_rows if self._pending_rows is not None else list(self.server.rows)
            self._pending_rows = sorted(base, key=lambda r: r[0], reverse=True)[:keep]
            return self
        if stmt.startswith("SELECT payload, sha256, uncompressed_bytes FROM titan_sqlite_snapshots"):
            self._last_rows = [
                (r[1], r[2], r[3]) for r in sorted(self.server.rows, key=lambda r: r[0], reverse=True)[:3]
            ]
            return self
        raise AssertionError(f"Unexpected SQL: {stmt}")

    def commit(self) -> None:
        if self.server.fail_commit:
            raise RuntimeError("simulated commit failure before confirmation")
        if self._pending_rows is not None:
            self.server.rows = self._pending_rows
            self._pending_rows = None
        self.server.commits += 1

    def fetchall(self):
        return list(self._last_rows)


# =============================================================================
# FASE 1 — PORTABILIDADE SELETIVA DA PR #38 (fetch_candles_windowed / coverage)
# =============================================================================


@pytest.mark.parametrize(
    "raw_tf,canonical_tf",
    [
        ("1m", "1m"),
        ("M1", "1m"),
        ("5m", "5m"),
        ("M5", "5m"),
        ("15m", "15m"),
        ("M15", "15m"),
        ("30m", "30m"),
        ("M30", "30m"),
        ("1h", "1h"),
        ("H1", "1h"),
    ],
)
def test_fetch_candles_windowed_and_coverage_all_timeframes(monkeypatch, raw_tf: str, canonical_tf: str) -> None:
    bar_ms = INTERVAL_MS[canonical_tf]
    start = 1_760_000_000_000 - (1_760_000_000_000 % bar_ms)
    total_bars = 10
    end = start + total_bars * bar_ms
    calls: list[tuple[str, int, int]] = []

    async def fake_fetch(client, symbol: str, interval: str, s: int, e: int):
        calls.append((interval, s, e))
        # Devolve fora de ordem + duplicata na fronteira para testar ordenação e deduplicação
        out = []
        t = s
        while t < e:
            out.append(_make_candle(t, symbol=symbol, interval=interval))
            t += bar_ms
        # Adiciona fronteira extra e duplicata
        out.append(_make_candle(e, symbol=symbol, interval=interval))
        out.append(_make_candle(s, symbol=symbol, interval=interval))
        return list(reversed(out))

    monkeypatch.setattr(service_module, "fetch_candles", fake_fetch)

    result1 = asyncio.run(
        service_module.fetch_candles_windowed(
            object(), "BTCUSDT.OTC", raw_tf, start, end, window_bars=4
        )
    )
    result2 = asyncio.run(
        service_module.fetch_candles_windowed(
            object(), "BTCUSDT.OTC", raw_tf, start, end, window_bars=4
        )
    )

    assert len(calls) == 6  # 3 janelas x 2 chamadas idempotentes
    assert all(iv == canonical_tf for iv, _, _ in calls)
    assert len(result1) == total_bars
    assert [c.open_time_ms for c in result1] == [start + i * bar_ms for i in range(total_bars)]
    # Idempotência estrita entre consultas repetidas
    assert [c.content_sha256() for c in result1] == [c.content_sha256() for c in result2]

    cov = service_module.candle_window_coverage(result1, raw_tf, start, end, min_bars=total_bars)
    assert cov["interval"] == canonical_tf
    assert cov["expected_count"] == total_bars
    assert cov["covered_count"] == total_bars
    assert cov["missing_count"] == 0
    assert cov["coverage_percent"] == 100.0
    assert cov["tail_contiguous"] is True
    assert cov["coverage_complete"] is True
    assert cov["decision"] == "OK"


def test_fetch_candles_windowed_rejects_invalid_interval_and_excessive_windows() -> None:
    with pytest.raises(ValueError, match="intervalo inválido"):
        asyncio.run(service_module.fetch_candles_windowed(object(), "BTCUSDT.OTC", "2m", 0, 600_000))

    start = 1_760_000_000_000
    # 100 barras com window_bars=1 e max_windows=10 deve falhar de forma segura
    with pytest.raises(ValueError, match="limite seguro"):
        asyncio.run(
            service_module.fetch_candles_windowed(
                object(),
                "BTCUSDT.OTC",
                "1m",
                start,
                start + 100 * 60_000,
                window_bars=1,
                max_windows=10,
            )
        )


def test_fetch_candles_windowed_rejects_corrupt_ohlc_and_preserves_real_gaps(monkeypatch) -> None:
    bar_ms = INTERVAL_MS["1m"]
    start = 1_760_000_040_000
    end = start + 8 * bar_ms

    async def fake_fetch(client, symbol: str, interval: str, s: int, e: int):
        bars = []
        t = s
        while t < e:
            idx = (t - start) // bar_ms
            if idx == 3:
                # Lacuna real no provedor: NÃO deve ser sintetizada
                t += bar_ms
                continue
            if idx == 5:
                # OHLC inválido (high < low)
                bars.append(
                    _make_candle(t, symbol=symbol, interval=interval, open_p=100.0, high_p=95.0, low_p=105.0, close_p=100.0)
                )
            else:
                bars.append(_make_candle(t, symbol=symbol, interval=interval))
            t += bar_ms
        return bars

    monkeypatch.setattr(service_module, "fetch_candles", fake_fetch)

    candles = asyncio.run(
        service_module.fetch_candles_windowed(object(), "BTCUSDT.OTC", "1m", start, end, window_bars=4)
    )
    # 8 esperadas - 1 lacuna real - 1 OHLC inválido = 6 válidas (nenhuma fabricada)
    assert len(candles) == 6
    timestamps = [c.open_time_ms for c in candles]
    assert start + 3 * bar_ms not in timestamps
    assert start + 5 * bar_ms not in timestamps

    report = service_module.evaluate_windowed_candle_coverage(
        candles,
        symbol="BTCUSDT.OTC",
        interval="1m",
        start_ms=start,
        end_ms=end,
        min_bars=6,
        now_ms=end + 1000,
    )
    assert report["allowed"] is False
    assert report["decision"] == "AGUARDAR"
    assert report["coverage"]["missing_count"] == 2
    assert report["coverage"]["interior_missing_count"] == 2
    assert report["coverage"]["coverage_complete"] is False
    assert "TEMPORAL_GAP" in report["reasons"]


def test_candle_window_coverage_flags_invalid_ohlc_and_incomplete_candles_as_aguardar() -> None:
    bar_ms = INTERVAL_MS["5m"]
    start = 1_760_000_100_000 - (1_760_000_100_000 % bar_ms)
    end = start + 4 * bar_ms
    candles = [
        _make_candle(start, interval="5m"),
        _make_candle(start + bar_ms, interval="5m", high_p=90.0, low_p=110.0),  # OHLC inválido
        _make_candle(start + 2 * bar_ms, interval="5m", complete=False),  # incompleto
        _make_candle(start + 3 * bar_ms, interval="5m"),
    ]
    cov = service_module.candle_window_coverage(candles, "5m", start, end, min_bars=4)
    assert cov["invalid_ohlc_count"] == 1
    assert cov["incomplete_count"] == 1
    assert cov["covered_count"] == 2
    assert cov["missing_count"] == 2
    assert cov["coverage_complete"] is False
    assert cov["decision"] == "AGUARDAR"
    assert "INVALID_OHLC" in cov["gate_reasons"]
    assert "INCOMPLETE_CANDLE" in cov["gate_reasons"]



def test_fetch_candles_windowed_timeout_and_hub_backfill_incomplete_audit(monkeypatch, tmp_path: Path) -> None:
    async def slow_fetch(client, symbol: str, interval: str, s: int, e: int):
        await asyncio.sleep(0.2)
        return []

    monkeypatch.setattr(service_module, "fetch_candles", slow_fetch)
    with pytest.raises((asyncio.TimeoutError, TimeoutError)):
        asyncio.run(
            service_module.fetch_candles_windowed(
                object(),
                "BTCUSDT.OTC",
                "1m",
                1_760_000_040_000,
                1_760_000_040_000 + 5 * 60_000,
                window_timeout_s=0.01,
            )
        )

    # Novo contrato: Hub.backfill bloqueado não consulta provedor nem grava candles.
    store = Store(tmp_path / "hub-backfill.db")
    try:
        hub = service_module.Hub(store)
        monkeypatch.setattr(service_module, "ASSETS", ("BTCUSDT.OTC",))
        called = []

        async def partial_windowed(client, symbol: str, interval: str, s: int, e: int):
            called.append(symbol)
            bar_ms = INTERVAL_MS["1m"]
            first = ((s + bar_ms - 1) // bar_ms) * bar_ms
            return [_make_candle(first + i * bar_ms, symbol=symbol, interval="1m") for i in range(5)]

        monkeypatch.setattr(service_module, "fetch_candles_windowed", partial_windowed)
        asyncio.run(hub.backfill())
        assert called == []
        assert store._conn.execute("SELECT COUNT(*) FROM candles").fetchone()[0] == 0
        blocked = store._conn.execute(
            "SELECT kind FROM audit WHERE kind = 'startup_backfill_blocked'"
        ).fetchall()
        assert len(blocked) >= 1

        # Cobertura da auditoria de cobertura incompleta preservada com autorização explícita
        # somente de teste isolado (mock local, sem rede), revogada ao final.
        from app.collection_gate import SourceCategory, get_gate

        gate = get_gate()
        gate.grant_for_isolated_test(SourceCategory.MARKET_DATA)
        try:
            asyncio.run(hub.backfill())
        finally:
            gate.revoke_sync(reason="isolated_test_grant_end")
        assert called == ["BTCUSDT.OTC"]
        rows = store._conn.execute(
            "SELECT kind, payload_json FROM audit WHERE kind = 'startup_backfill_symbol_completed'"
        ).fetchall()
        assert len(rows) == 1
        assert '"coverage_complete": false' in rows[0][1] or '"coverage_complete":false' in rows[0][1]
        assert '"decision": "AGUARDAR"' in rows[0][1] or '"decision":"AGUARDAR"' in rows[0][1]
        # Após revogar, volta a bloquear.
        called.clear()
        asyncio.run(hub.backfill())
        assert called == []
    finally:
        store.close()

def test_main_startup_local_sqlite_independent_when_database_url_unset(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setattr(main_module, "DATA", tmp_path / "local-only.db")

    app = main_module.build_app()
    with TestClient(app) as client:
        assert app.state.neon_persistence.is_enabled() is False
        status = app.state.neon_persistence.status()
        assert status["mode"] == "local_sqlite_wal_only"
        assert status["startup_status"] == "disabled_local_only"
        assert status["staging_validated"] is False
        assert app.state.persistence_task is None
        res = client.get("/healthz")
        assert res.status_code == 200
        assert res.json() == {"ok": True}

        # Endpoint /api/diagnostics/persistence protegido por PasswordGate (401 sem auth, 200 com Basic)
        import base64
        monkeypatch.setenv("APP_PASSWORD", "teste-ci-sem-segredo")
        assert client.get("/api/diagnostics/persistence").status_code == 401
        token = base64.b64encode(b"titan:teste-ci-sem-segredo").decode("ascii")
        diag = client.get("/api/diagnostics/persistence", headers={"Authorization": f"Basic {token}"})
        assert diag.status_code == 200
        body = diag.json()
        assert body["enabled"] is False
        assert body["staging_validated"] is False


def test_main_startup_degrades_cleanly_when_neon_unavailable_and_redacts_credentials(
    monkeypatch, tmp_path: Path
) -> None:
    secret_pwd = "UltraSecretNeonPass99!"
    dsn = f"postgresql://titan_user:{secret_pwd}@ep-down.neon.tech:5432/neondb?sslmode=require"
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setattr(main_module, "DATA", tmp_path / "degraded-local.db")

    attempts = 0

    def unreachable_connector(url: str, timeout: int):
        nonlocal attempts
        attempts += 1
        raise ConnectionError(f"failed to connect to {url} password={secret_pwd}")

    cfg = NeonPersistenceConfig(
        connect_timeout_s=2,
        max_retries=2,
        base_backoff_s=0.0,
        enable_periodic_loop=False,
        shutdown_timeout_s=1.0,
    )
    app = main_module.build_app(neon_connector=unreachable_connector, neon_config=cfg)
    with TestClient(app) as client:
        st = app.state.neon_persistence.status()
        assert st["enabled"] is True
        assert st["startup_status"] == "degraded_local_fallback"
        assert st["staging_validated"] is False
        assert st["last_startup_error_type"] == "ConnectionError"
        # Nenhuma credencial pode vazar em target ou mensagens de erro
        serialized = str(st)
        assert secret_pwd not in serialized
        assert "titan_user" not in serialized
        assert "ep-down.neon.tech:5432/neondb" in st["target"]
        # SQLite local segue operacional normalmente
        assert client.get("/healthz").status_code == 200
    assert attempts >= 2  # retries de boot + shutdown


def test_main_full_lifecycle_roundtrip_and_corrupt_local_recovery(monkeypatch, tmp_path: Path) -> None:
    server = _MockPostgresServer()
    dsn = "postgresql://u:s3cr3t@ep-mock.neon.tech/neondb"
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    db_path = tmp_path / "roundtrip.db"
    monkeypatch.setattr(main_module, "DATA", db_path)

    cfg = NeonPersistenceConfig(
        connect_timeout_s=3,
        max_retries=2,
        base_backoff_s=0.0,
        enable_periodic_loop=False,
        shutdown_timeout_s=3.0,
    )

    # 1. Primeiro boot sem snapshot prévio: fallback local, insere candle e salva snapshot no shutdown
    app1 = main_module.build_app(neon_connector=server.connect, neon_config=cfg)
    with TestClient(app1):
        c = _make_candle(1_760_000_040_000, symbol="BTCUSDT.OTC", interval="1m")
        assert app1.state.hub.store.insert_candle(c) is True
    assert server.commits == 1
    assert server.lock_acquisitions == 1
    assert len(server.rows) == 1

    # 2. Corrompe arquivo local e reinicia: preserva corrompido e restaura do Neon com integrity_check
    db_path.write_bytes(b"NOT_A_VALID_SQLITE_DATABASE_HEADER_CORRUPT")
    app2 = main_module.build_app(neon_connector=server.connect, neon_config=cfg)
    with TestClient(app2):
        st2 = app2.state.neon_persistence.status()
        assert st2["startup_status"] == "restored_from_neon"
        assert st2["restored_from_neon"] is True
        count, tip = app2.state.hub.store.candle_tip("BTCUSDT.OTC", "1m")
        assert count == 1
        assert tip == 1_760_000_040_000

    preserved_corrupt = list(tmp_path.glob("roundtrip.db.corrupt-*.sqlite3"))
    assert len(preserved_corrupt) == 1
    assert preserved_corrupt[0].read_bytes().startswith(b"NOT_A_VALID_SQLITE")


def test_corrupt_local_preserved_when_neon_unavailable_never_destroys_evidence(
    monkeypatch, tmp_path: Path
) -> None:
    dsn = "postgresql://u:p@ep-down.neon.tech/neondb?sslmode=require"
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    db_path = tmp_path / "corrupt-offline.db"
    db_path.write_bytes(b"CORRUPTED_LOCAL_EVIDENCE_BYTES")
    monkeypatch.setattr(main_module, "DATA", db_path)

    def down(url: str, timeout: int):
        raise TimeoutError("neon unreachable")

    cfg = NeonPersistenceConfig(max_retries=1, base_backoff_s=0.0, enable_periodic_loop=False)
    app = main_module.build_app(neon_connector=down, neon_config=cfg)
    with TestClient(app):
        st = app.state.neon_persistence.status()
        assert st["startup_status"] == "local_corrupt_preserved_neon_unavailable"
        assert st["local_corrupt_preserved_path"] is not None
        preserved = Path(st["local_corrupt_preserved_path"])
        assert preserved.exists()
        assert preserved.read_bytes() == b"CORRUPTED_LOCAL_EVIDENCE_BYTES"


def test_unconfirmed_snapshot_is_never_marked_valid(tmp_path: Path) -> None:
    store = Store(tmp_path / "unconfirmed.db")
    server = _MockPostgresServer(fail_commit=True)
    metrics = SnapshotMetrics()
    try:
        ok = save_snapshot_guarded(
            store,
            database_url="postgresql://u:p@ep-mock.neon.tech/neondb",
            connector=server.connect,
            metrics=metrics,
            max_retries=1,
            base_backoff_s=0.0,
        )
        assert ok is False
        assert metrics.attempts == 1
        assert metrics.successes == 0
        assert metrics.failures == 1
        assert metrics.last_sha256 is None
        assert server.commits == 0
        assert len(server.rows) == 0
    finally:
        store.close()


def test_concurrent_replica_snapshots_serialized_by_advisory_lock(tmp_path: Path) -> None:
    server = _MockPostgresServer()
    store1 = Store(tmp_path / "replica1.db")
    store2 = Store(tmp_path / "replica2.db")
    try:
        store1.insert_candle(_make_candle(1_760_000_040_000))
        store2.insert_candle(_make_candle(1_760_000_100_000))

        def run_writer(st: Store) -> bool:
            return save_snapshot_guarded(
                st,
                database_url="postgresql://u:p@ep-mock.neon.tech/neondb",
                keep=2,
                connector=server.connect,
                max_retries=1,
                base_backoff_s=0.0,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_writer, store1)
            f2 = pool.submit(run_writer, store2)
            assert f1.result() is True
            assert f2.result() is True

        assert server.concurrent_overlap_detected is False
        assert server.lock_acquisitions == 2
        assert server.commits == 2
        assert len(server.rows) == 2
    finally:
        store1.close()
        store2.close()


def test_retry_backoff_upper_bounds_and_shutdown_timeout(tmp_path: Path) -> None:
    sleeps: list[float] = []
    calls = 0

    def always_fail(dsn: str, timeout: int):
        nonlocal calls
        calls += 1
        raise TimeoutError("cold start timeout")

    with pytest.raises(TimeoutError):
        connect_with_retry(
            "postgresql://u:p@ep-free.neon.tech/neondb",
            connector=always_fail,
            max_retries=99,  # deve ser limitado por MAX_RETRIES_CAP
            base_backoff_s=1.0,
            max_backoff_s=2.0,
            max_total_backoff_s=3.5,
            sleep_fn=sleeps.append,
        )
    assert calls == MAX_RETRIES_CAP
    assert sum(sleeps) <= 3.5 + 1e-9
    assert all(s <= 2.0 for s in sleeps)

    # Shutdown snapshot não pode travar indefinidamente
    store = Store(tmp_path / "shutdown-timeout.db")
    try:
        def slow_connector(dsn: str, timeout: int):
            time.sleep(1.5)
            raise TimeoutError("late")

        lifecycle = NeonPersistenceLifecycle(
            config=NeonPersistenceConfig(
                database_url="postgresql://u:p@ep-free.neon.tech/neondb",
                max_retries=1,
                base_backoff_s=0.0,
                shutdown_timeout_s=0.5,
            ),
            connector=slow_connector,
        )
        async def _timed_shutdown():
            t0 = time.monotonic()
            res = await lifecycle.shutdown_snapshot(store)
            return res, time.monotonic() - t0

        ok, elapsed = asyncio.run(_timed_shutdown())
        assert ok is False
        assert elapsed < 0.9
        assert lifecycle.metrics.last_error_type == "TimeoutError"
    finally:
        store.close()


def test_credential_redaction_and_dynamic_database_url_reading(monkeypatch) -> None:
    leaked = "FATAL: password=MySecret123 for postgresql://admin:TopSecret456@ep-x.neon.tech/db"
    redacted = redact_credentials(leaked)
    assert "MySecret123" not in redacted
    assert "TopSecret456" not in redacted
    assert "admin" not in redacted
    assert "ep-x.neon.tech/db" in redacted

    monkeypatch.delenv("DATABASE_URL", raising=False)
    lc = NeonPersistenceLifecycle()
    assert lc.is_enabled() is False
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@ep-dyn.neon.tech/neondb")
    assert lc.is_enabled() is True
    assert sanitize_dsn(lc.current_dsn()) == "postgresql://***:***@ep-dyn.neon.tech/neondb"


def test_all_backend_modules_importable_and_repo_protected_hashes_intact() -> None:
    imported = 0
    for mod in pkgutil.iter_modules(app_pkg.__path__):
        importlib.import_module(f"app.{mod.name}")
        imported += 1
    assert imported >= 77

    root = Path(__file__).resolve().parents[2]
    expected_hashes = {
        "backend/app/http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
        "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
        "backend/requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
    }
    for rel, expected in expected_hashes.items():
        actual = hashlib.sha256((root / rel).read_bytes()).hexdigest()
        assert actual == expected, f"Protected file hash mismatch: {rel}"
