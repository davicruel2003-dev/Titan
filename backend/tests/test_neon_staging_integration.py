"""Neon Isolated Staging Integration Suite (Offline CI Verification + Opt-In Staging Gate).

- Offline verification tests ALWAYS run in CI (0 skips) without connecting to any external database.
- The real Neon staging test is strictly opt-in and skipped unless BOTH
  TITAN_RUN_NEON_STAGING_TESTS=1 and TITAN_NEON_STAGING_URL are explicitly provided under
  human authorization. Production URLs and credentials are never touched.
"""

from __future__ import annotations

import os
from pathlib import Path
import pytest

from app.front_d_evidence_infrastructure import (
    _canonical_sqlite_records_sha256,
    run_offline_neon_staging_harness,
)
from app.neon_persistence_guard import (
    CORE_OPERATIONAL_TABLES,
    NeonPersistenceConfig,
    NeonPersistenceLifecycle,
    enforce_sslmode_require,
    redact_credentials,
    restore_sqlite_guarded,
    sanitize_dsn,
    save_snapshot_guarded,
    sqlite_integrity_ok,
)
from app.store import Store


def test_neon_staging_offline_7_properties_always_run_in_ci(tmp_path: Path) -> None:
    """Verify all 7 Neon staging properties offline (schema, R/W, tx, idempotency, recovery, concurrency, audit, SHA-256)."""
    report = run_offline_neon_staging_harness(work_dir=tmp_path)
    assert report["all_offline_checks_passed"] is True
    assert report["properties_passed"] == 7
    assert report["properties_total"] == 7
    assert report["staging_validated"] is False
    assert report["live_neon_connected"] is False
    assert report["psycopg_installed_by_harness"] is False
    assert report["credentials_redacted"] is True
    assert "candles" in CORE_OPERATIONAL_TABLES


def test_neon_staging_dsn_security_and_ssl_enforcement() -> None:
    raw_dsn = "postgresql://staging_user:super_secret_pw@ep-staging.neon.tech/titan_staging"
    enforced = enforce_sslmode_require(raw_dsn)
    assert "sslmode=require" in enforced
    sanitized = sanitize_dsn(enforced)
    assert "super_secret_pw" not in sanitized
    assert "super_secret_pw" not in redact_credentials(f"connect failed: {raw_dsn}")


@pytest.mark.skipif(
    os.environ.get("TITAN_RUN_NEON_STAGING_TESTS") != "1"
    or not os.environ.get("TITAN_NEON_STAGING_URL", "").strip(),
    reason=(
        "Opt-in real Neon staging integration test: requires explicit human authorization "
        "(TITAN_RUN_NEON_STAGING_TESTS=1 and isolated TITAN_NEON_STAGING_URL)."
    ),
)
def test_real_neon_isolated_staging_roundtrip_opt_in(tmp_path: Path) -> None:
    """Execute read/write, backup, restore, audit, and SHA-256 integrity against isolated Neon staging."""
    staging_url = os.environ["TITAN_NEON_STAGING_URL"].strip()
    assert "staging" in staging_url.lower(), (
        "Safety guard: TITAN_NEON_STAGING_URL must target an explicitly named staging database."
    )

    db_path = tmp_path / "titan_staging_roundtrip.sqlite3"
    restored_path = tmp_path / "titan_staging_restored.sqlite3"
    store = Store(db_path)
    try:
        base_ms = 1_767_225_600_000
        store.upsert_candles(
            "EURUSD.OTC",
            "1m",
            [(base_ms + i * 60_000, 1.1000, 1.1010, 1.0990, 1.1005, 100.0) for i in range(10)],
        )
        store.archive_and_open_session(base_ms + 900_000)
        sha_before = _canonical_sqlite_records_sha256(db_path)

        saved = save_snapshot_guarded(store, database_url=staging_url, keep=3, max_retries=2)
        assert saved is True

        restored = restore_sqlite_guarded(restored_path, database_url=staging_url, max_retries=2)
        assert restored is True
        assert sqlite_integrity_ok(restored_path) is True

        sha_after = _canonical_sqlite_records_sha256(restored_path)
        assert sha_after == sha_before

        lifecycle = NeonPersistenceLifecycle(
            config=NeonPersistenceConfig(database_url=staging_url, max_retries=2)
        )
        status = lifecycle.bootstrap_restore(restored_path)
        assert status["startup_status"] == "local_healthy_preserved"
    finally:
        store.close()
