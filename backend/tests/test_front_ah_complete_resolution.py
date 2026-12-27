"""Testes de regressão e auditoria integral da Frente AH.

Valida:
1. Eliminação de drift numérico entre Frente AE/AF (AUDITED_FRONT_AE_CONFIGURATIONS) e
   Frente AG (CONSOLIDATED_CONFIG_CLASSIFICATIONS) dentro de /api/evidence-center.
2. Correção do Service Worker (frontend/sw.js) para nunca cachear respostas HTTP não-OK (503/401/500).
3. Correção da reconexão WebSocket /ws em frontend/app.js (limpeza de socket, onerror e backoff exponencial limitado).
4. Persistência SQLite WAL (integridade, backup, restore, concorrência) e diagnóstico sanitizado Neon.
5. Preservação das 12 travas permanentes, política de não promoção, 5 hashes protegidos e ausência de segredos vazados.
"""

from __future__ import annotations

import base64
import hashlib
import re
import sqlite3
import threading
from pathlib import Path

from fastapi.testclient import TestClient

from app.front_aa_evidence_governance import (
    FRONT_AA_LOCK_STATE,
    PROTECTED_FILES_EXPECTED_SHA256,
    build_evidence_center_payload,
    verify_protected_files_integrity,
)
from app.front_af_independent_audit import AUDITED_FRONT_AE_CONFIGURATIONS
from app.front_ag_scientific_freeze import (
    CONSOLIDATED_CONFIG_CLASSIFICATIONS,
    FRONT_AG_PERMANENT_LOCKS,
    evaluate_promotion_request,
)
from app.main import build_app
from app.neon_persistence_guard import redact_credentials
from app.candles import Candle
from app.safety import CANDLE_SOURCES
from app.store import Store

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_zero_numerical_drift_between_front_af_and_front_ag_in_evidence_center():
    """Garante fonte única de verdade para C0–C4 sem divergência de EV, LCB95, cobertura ou hit rate."""
    payload = build_evidence_center_payload()
    ae_cfgs = payload["front_ae_selective_accuracy_audit"]["configurations"]
    ag_cfgs = payload["front_ag_scientific_freeze"]["predictive_research_freeze"]["configurations"]

    assert set(ag_cfgs.keys()) == set(AUDITED_FRONT_AE_CONFIGURATIONS.keys())
    for name, src in AUDITED_FRONT_AE_CONFIGURATIONS.items():
        ag = ag_cfgs[name]
        ae = ae_cfgs[name]
        assert ag["classification"] == src["classification"] == ae["classification"]
        assert ag["decided_signals"] == int(src["effective_denominator_decided"])
        assert ag["coverage_pct"] == round(float(src["coverage"]) * 100.0, 4)
        assert ag["hit_rate_pct"] == round(float(src["hit_rate"]) * 100.0, 4)
        assert ag["delta_pp_vs_baseline"] == float(src["delta_vs_baseline_pp"])
        assert ag["ev_net_bps"] == float(src["net_ev_observed_bps"]) == float(ae["net_ev_observed_bps"])
        assert ag["ev_net_lcb95_bps"] == float(src["ev_lcb_95_observed_bps"]) == float(ae["ev_lcb_95_observed_bps"])
        assert ag["ev_net_bps"] < 0.0
        assert ag["ev_net_lcb95_bps"] < 0.0
        assert ag["economically_approved"] is False
        assert ag["predictive_promotion_allowed"] is False


def test_service_worker_never_caches_non_ok_responses():
    """Regressão: frontend/sw.js deve gravar no cache apenas respostas HTTP 2xx (response.ok)."""
    sw_text = (REPO_ROOT / "frontend" / "sw.js").read_text(encoding="utf-8")
    assert "if (response && response.ok)" in sw_text
    assert 'url.pathname.startsWith("/api/") || url.pathname === "/ws"' in sw_text


def test_frontend_ws_reconnect_has_bounded_exponential_backoff_and_cleanup():
    """Regressão: connectStream() em frontend/app.js deve limpar socket anterior, tratar onerror e usar backoff limitado."""
    app_js = (REPO_ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    assert "STREAM_RETRY_MIN_MS = 1000" in app_js
    assert "STREAM_RETRY_MAX_MS = 15000" in app_js
    assert "function scheduleStreamReconnect()" in app_js
    assert "socket.onerror = () =>" in app_js
    assert "streamRetryMs = STREAM_RETRY_MIN_MS;" in app_js


def test_sqlite_wal_backup_restore_concurrency_and_sanitized_diagnostics(tmp_path, monkeypatch):
    """Valida integridade SQLite WAL, backup/restore atômico, concorrência e diagnóstico sanitizado."""
    db_path = tmp_path / "titan_ah.db"
    store = Store(db_path)
    try:
        errors: list[Exception] = []

        def worker(idx: int) -> None:
            try:
                store.insert_candle(
                    Candle(
                        symbol="BTCUSDT.OTC",
                        interval="1m",
                        open_time_ms=1700000000000 + idx * 60000,
                        open=100.0 + idx,
                        high=101.0 + idx,
                        low=99.0 + idx,
                        close=100.5 + idx,
                        volume=10.0,
                        source=next(iter(CANDLE_SOURCES)),
                        received_at_ms=1700000000500 + idx * 60000,
                        complete=True,
                    )
                )
            except Exception as exc:  # pragma: no cover - falha esperada = 0
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []

        backup_path = tmp_path / "backup.sqlite3"
        meta = store.backup_to(backup_path)
        assert meta["integrity"] == "ok"
        assert meta["size_bytes"] > 0
        assert len(meta["sha256"]) == 64

        restored = sqlite3.connect(backup_path)
        try:
            assert restored.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            count = restored.execute("SELECT COUNT(*) FROM candles").fetchone()[0]
            assert count == 8
        finally:
            restored.close()
    finally:
        store.close()

    # Diagnóstico sanitizado via API protegida
    monkeypatch.setenv("APP_PASSWORD", "ah-test-pass")
    app = build_app(store=Store(db_path))
    auth = "Basic " + base64.b64encode(b"titan:ah-test-pass").decode("ascii")
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/diagnostics/persistence").status_code == 401
        resp = client.get("/api/diagnostics/persistence", headers={"Authorization": auth})
        assert resp.status_code == 200
        diag = resp.json()
        assert "sqlite" in str(diag).lower() or "mode" in diag or "enabled" in diag
        assert "password=" not in str(diag).lower()

        ec_resp = client.get("/api/evidence-center", headers={"Authorization": auth})
        assert ec_resp.status_code == 200
        ec_data = ec_resp.json()
        assert ec_data["decision"] == "AGUARDAR"
        assert ec_data["front_ag_scientific_freeze"]["predictive_research_freeze"]["configurations"]["C2_UNCERTAINTY"]["ev_net_bps"] == -10.5536

    # Redação de credenciais em mensagens de erro
    leaked = "psycopg.OperationalError: postgresql://titan_user:UltraSecret99@ep-neon.aws.neon.tech/neondb?sslmode=require"
    sanitized = redact_credentials(leaked)
    assert "UltraSecret99" not in sanitized


def test_permanent_locks_non_promotion_protected_hashes_and_no_secret_leaks():
    """Valida as 12 travas permanentes, política de não promoção, hashes protegidos e ausência de segredos reais."""
    expected_locks = {
        "XGLOBAL_DEPENDENCY_ENABLED": False,
        "PAID_MANDATORY_DEPENDENCY": False,
        "REAL_ORDERS": 0,
        "LIVE_EXECUTION": "DISABLED",
        "LIVE_COLLECTION_ENABLED": False,
        "LIVE_BROKER_CONNECTION_ENABLED": False,
        "HOLDOUT": "FROZEN_AND_UNTOUCHED",
        "SYNTHETIC_DATA": "PROHIBITED",
        "MARTINGALE": "1.0x_HARD_BLOCKED",
        "predictive_influence_authorized": False,
        "can_override_operational_contract": False,
        "can_change_decision_from_aguardar": False,
    }
    for k, v in expected_locks.items():
        assert FRONT_AA_LOCK_STATE[k] == v
        assert FRONT_AG_PERMANENT_LOCKS[k] == v
    assert FRONT_AG_PERMANENT_LOCKS["DECISION"] == "AGUARDAR"

    # Política de não promoção deve bloquear qualquer tentativa sem todos os critérios
    promo = evaluate_promotion_request(
        candidate_name="C1_QUALITY",
        independent_replication=True,
    )
    assert promo["promotion_approved"] is False
    promo_all = evaluate_promotion_request(
        candidate_name="C1_QUALITY",
        independent_replication=True,
        prospective_out_of_sample=True,
        statistically_valid_after_multiple_testing=True,
        economically_positive_net_ev_lcb95=True,
        execution_costs_measured_not_unknown=True,
        same_target_market_domain=True,
        explicit_human_approval=True,
    )
    assert promo_all["promotion_approved"] is False

    # 3 arquivos protegidos do repositório com hash exato
    integrity = verify_protected_files_integrity()
    assert integrity["all_present_match"] is True
    for rel, expected_sha in PROTECTED_FILES_EXPECTED_SHA256.items():
        if rel.startswith("/workspace/"):
            p = Path(rel)
            if p.exists():
                h = hashlib.sha256()
                with p.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(65536), b""):
                        h.update(chunk)
                assert h.hexdigest() == expected_sha
        else:
            p = REPO_ROOT / rel
            assert hashlib.sha256(p.read_bytes()).hexdigest() == expected_sha

    # Ausência de credenciais reais em backend/ e frontend/
    secret_patterns = [
        re.compile(r"hf_[A-Za-z0-9]{20,}"),
        re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
        re.compile(r"rnd_[A-Za-z0-9]{20,}"),
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ]
    for folder in ("backend", "frontend"):
        for path in (REPO_ROOT / folder).rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in (".png", ".ico", ".db"):
                continue
            if path.name == "lightweight-charts.js":
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for rx in secret_patterns:
                assert rx.search(text) is None, f"Possível segredo encontrado em {path}"
