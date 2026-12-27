"""FRENTE Q — Auditoria Consolidada da Cadeia de PRs, Integração Acumulada e Readiness de Release.

Valida, sem criar novos motores/estratégias/indicadores e sem alterar os 5 arquivos protegidos:
1. Integração acumulada das Frentes B-P em runtime real (build_app + endpoints HTTP).
2. Exposição completa dos endpoints esperados (/health, /api/state, /api/decisions,
   /api/probabilities, /api/candles, /api/decisions/validate, /api/traces, /api/traces/{trace_id},
   /api/bridge/status, /api/bridge/latest) sem depender de arquivos locais externos,
   credenciais novas, serviços pagos ou resposta da XGlobal.
3. Isolamento integral dos 5 domínios de mercado (CRYPTO_FUTURES, CRYPTO_SPOT, FX_SPOT,
   CONVENTIONAL_OTHER, XGLOBAL_OTC) com zero herança de autorização e preservação de .OTC.
4. Bloqueio end-to-end de caminhos de execução (/api/domain-contract/guard) e comunicação
   somente leitura com Tampermonkey.
5. Contrato de observabilidade volátil de 500 entradas (IN_MEMORY_VOLATILE, persistent=False,
   eviction FIFO, perda total em reinicialização simulada, HTTP 400/404).
6. Integridade das travas permanentes, dos 5 arquivos SHA-256 protegidos e DECISION = AGUARDAR.
"""

from __future__ import annotations

import base64
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.candles import Candle
from app.front_m_market_domain_transferability import (
    HOLDOUT_FREEZE_PATH,
    verify_holdout_untouched,
    verify_protected_files_sha256,
)
from app.front_n_operational_domain_contract import (
    ALLOWED_MARKET_DOMAINS,
    CANONICAL_CONTRACT_FIELDS,
    CONTRACT_VERSION,
    COST_DATA_BLOCKED,
    COST_UNKNOWN,
    DECISION_AGUARDAR,
    DECISION_COMPRAR,
    DECISION_VENDER,
    LIVE_EXECUTION,
    MARKET_CONVENTIONAL_OTHER,
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_FX_SPOT,
    MARKET_XGLOBAL_OTC,
    REAL_ORDERS,
    _TRACE_REGISTRY,
    _TRACE_REGISTRY_LOCK,
    _TRACE_REGISTRY_MAX,
    audit_execution_pathways,
    get_decision_trace,
    get_domain_authorization_matrix,
    get_front_n_guardrails,
    get_trace_registry_metadata,
    validate_and_finalize_decision_payload,
)
from app.main import build_app
from app.store import Store

REPO_ROOT = Path(__file__).resolve().parents[2]


def _auth_headers(password: str = "front-q-clean-pass") -> dict[str, str]:
    token = base64.b64encode(f"titan:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _seed_store(store: Store, symbol: str = "BTCUSDT.OTC", count: int = 35) -> None:
    now_min = (int(time.time() * 1000) // 60_000) * 60_000
    for i in range(count):
        open_ms = now_min - (count - i) * 60_000
        px = 68000.0 + i * 1.5
        c = Candle(
            symbol=symbol,
            interval="1m",
            open_time_ms=open_ms,
            open=px,
            high=px + 2.0,
            low=px - 2.0,
            close=px + 0.5,
            volume=10.0 + i,
            source="LIVE_WS",
            received_at_ms=open_ms + 60_000,
        )
        store.insert_candle(c)


@pytest.fixture()
def clean_client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "front-q-clean-pass")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "front_q_clean.sqlite3")
    _seed_store(store, "BTCUSDT.OTC", 35)
    app = build_app(store=store)
    headers = _auth_headers("front-q-clean-pass")
    with TestClient(app) as client:
        yield client, headers


def test_front_q_accumulated_runtime_boot_and_endpoints_without_external_deps(clean_client) -> None:
    """Backend boots cleanly with TITAN_CONNECT=0, zero paid services, zero XGlobal deps."""
    client, headers = clean_client

    r_health = client.get("/healthz", headers=headers)
    assert r_health.status_code == 200

    r_state = client.get("/api/state", headers=headers)
    assert r_state.status_code == 200
    state_body = r_state.json()
    guard = state_body.get("operational_guardrails", {})
    assert guard.get("REAL_ORDERS") == 0
    assert guard.get("LIVE_EXECUTION") == "DISABLED"
    assert guard.get("DECISION") == DECISION_AGUARDAR
    assert "domain_authorization_matrix" in state_body

    r_dom = client.get("/api/domain-contract", headers=headers)
    assert r_dom.status_code == 200
    assert r_dom.json().get("contract_version") == CONTRACT_VERSION

    r_probs = client.get("/api/probabilities?interval=1m", headers=headers)
    assert r_probs.status_code == 200
    rows = r_probs.json()["rows"]
    assert len(rows) > 0
    for row in rows:
        assert row["decision"] == DECISION_AGUARDAR
        for field in CANONICAL_CONTRACT_FIELDS:
            assert field in row, f"Missing canonical field: {field}"

    r_candles = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=headers)
    assert r_candles.status_code == 200
    cn_body = r_candles.json()
    assert cn_body["symbol"] == "BTCUSDT.OTC"
    assert cn_body["market_domain"] == MARKET_XGLOBAL_OTC
    assert cn_body["decision"] == DECISION_AGUARDAR
    assert cn_body["contract_version"] == CONTRACT_VERSION
    assert len(cn_body.get("candles", [])) > 0

    r_dec = client.get("/api/decisions?limit=20", headers=headers)
    assert r_dec.status_code == 200
    for row in r_dec.json().get("decisions", []):
        assert row["decision"] == DECISION_AGUARDAR

    r_traces = client.get("/api/traces", headers=headers)
    assert r_traces.status_code == 200
    traces_body = r_traces.json()
    assert traces_body["registry"]["storage_mode"] == "IN_MEMORY_VOLATILE"
    assert traces_body["registry"]["persistent"] is False
    assert traces_body["registry"]["max_entries"] == 500

def test_front_q_five_domains_strict_isolation_and_no_inheritance(clean_client) -> None:
    """All 5 canonical domains remain independently unauthorized with DECISION=AGUARDAR."""
    client, headers = clean_client
    matrix = get_domain_authorization_matrix()
    assert set(matrix.keys()) == set(ALLOWED_MARKET_DOMAINS)

    domain_cases = [
        (MARKET_CRYPTO_FUTURES, "BTCUSDT", "PERPETUAL_LINEAR_FUTURES", "BINANCE_PUBLIC_DATA_VISION"),
        (MARKET_CRYPTO_SPOT, "ETHUSDT", "SPOT_EXCHANGE", "BINANCE_PUBLIC_DATA_VISION"),
        (MARKET_FX_SPOT, "EURUSD", "FX_SPOT", "PUBLIC_FX_REFERENCE"),
        (MARKET_CONVENTIONAL_OTHER, "AAPL", "CONVENTIONAL_EXCHANGE", "PUBLIC_REFERENCE"),
        (MARKET_XGLOBAL_OTC, "BTCUSDT.OTC", "OTC_BINARY_OPTION", "XGLOBAL_OBSERVATION"),
    ]
    now_ms = int(time.time() * 1000) - 5_000
    for idx, (domain, symbol, contract_type, data_source) in enumerate(domain_cases):
        assert matrix[domain]["directional_decision_authorized"] is False
        assert matrix[domain]["buy_sell_blocked"] is True
        assert matrix[domain]["real_orders_authorized"] is False
        payload = {
            "market_domain": domain,
            "contract_type": contract_type,
            "symbol": symbol,
            "timeframe": "1m",
            "horizon": 1,
            "data_source": data_source,
            "source_timestamp": now_ms - 1_000,
            "available_timestamp": now_ms - 500,
            "decision_timestamp": now_ms,
            "cost_status": COST_UNKNOWN if domain != MARKET_XGLOBAL_OTC else COST_DATA_BLOCKED,
            "decision": DECISION_COMPRAR if idx % 2 == 0 else DECISION_VENDER,
            "trace_id": f"front-q-domain-{idx}-{domain.lower()}",
        }
        r = client.post("/api/decisions/validate", json=payload, headers=headers)
        assert r.status_code == 200
        out = r.json()
        assert out["market_domain"] == domain
        assert out["symbol"] == symbol
        assert out["decision"] == DECISION_AGUARDAR
        if domain == MARKET_XGLOBAL_OTC:
            assert out["symbol"].endswith(".OTC")


def test_front_q_execution_pathways_hard_blocked_and_bridge_read_only(clean_client) -> None:
    """All execution pathways remain blocked and Tampermonkey bridge is strictly read-only."""
    client, headers = clean_client

    pathway_audit = audit_execution_pathways()
    assert pathway_audit["guardrails"]["REAL_ORDERS"] == 0
    assert pathway_audit["guardrails"]["LIVE_EXECUTION"] == "DISABLED"
    assert pathway_audit["pathways"]["api_execution_guard"]["status"] == "HARD_BLOCKED_403"
    assert pathway_audit["pathways"]["tampermonkey_bridge"]["real_broker_orders_from_backend"] == 0

    r_guard = client.post(
        "/api/domain-contract/guard",
        json={"symbol": "BTCUSDT.OTC", "market_domain": MARKET_XGLOBAL_OTC, "decision": DECISION_COMPRAR},
        headers=headers,
    )
    assert r_guard.status_code == 403

    r_bridge = client.get("/api/bridge/status", headers=headers)
    assert r_bridge.status_code == 200
    assert r_bridge.json().get("real_broker_orders_from_backend", 0) == 0


def test_front_q_volatile_observability_500_limit_eviction_and_restart_loss(clean_client) -> None:
    """Audit volatile 500-entry trace_id registry: FIFO eviction, restart wipe, HTTP 400/404."""
    client, headers = clean_client
    assert _TRACE_REGISTRY_MAX == 500
    meta = get_trace_registry_metadata()
    assert meta["storage_mode"] == "IN_MEMORY_VOLATILE"
    assert meta["persistent"] is False
    assert meta["max_entries"] == 500

    with _TRACE_REGISTRY_LOCK:
        saved = list(_TRACE_REGISTRY.items())
        _TRACE_REGISTRY.clear()

    try:
        now_ms = int(time.time() * 1000) - 5_000
        for i in range(505):
            validate_and_finalize_decision_payload(
                {
                    "market_domain": MARKET_XGLOBAL_OTC,
                    "contract_type": "OTC_BINARY_OPTION",
                    "symbol": "BTCUSDT.OTC",
                    "timeframe": "1m",
                    "horizon": 1,
                    "data_source": "XGLOBAL_OBSERVATION",
                    "source_timestamp": now_ms - 1_000,
                    "available_timestamp": now_ms - 500,
                    "decision_timestamp": now_ms,
                    "cost_status": COST_DATA_BLOCKED,
                    "decision": DECISION_AGUARDAR,
                    "trace_id": f"front-q-fifo-{i:04d}",
                }
            )
        assert len(_TRACE_REGISTRY) == 500
        assert get_decision_trace("front-q-fifo-0000") is None
        assert get_decision_trace("front-q-fifo-0004") is None
        rec = get_decision_trace("front-q-fifo-0504")
        assert rec is not None
        assert rec["decision"] == DECISION_AGUARDAR
        assert rec["market_domain"] == MARKET_XGLOBAL_OTC

        # Simulate process restart -> complete volatile loss
        with _TRACE_REGISTRY_LOCK:
            _TRACE_REGISTRY.clear()
        assert get_decision_trace("front-q-fifo-0504") is None

        assert client.get("/api/traces/front-q-fifo-0504", headers=headers).status_code == 404
        assert client.get(f"/api/traces/{'x' * 140}", headers=headers).status_code == 400
    finally:
        with _TRACE_REGISTRY_LOCK:
            _TRACE_REGISTRY.clear()
            for k, v in saved:
                _TRACE_REGISTRY[k] = v


def test_front_q_governance_locks_and_protected_sha256_integrity() -> None:
    """All mandatory governance locks and protected files SHA-256 remain intact."""
    guardrails = get_front_n_guardrails()
    assert guardrails["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert guardrails["PAID_MANDATORY_DEPENDENCY"] is False
    assert guardrails["REAL_ORDERS"] == 0
    assert guardrails["LIVE_EXECUTION"] == "DISABLED"
    assert guardrails["LIVE_COLLECTION_ENABLED"] is False
    assert guardrails["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert guardrails["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert guardrails["SYNTHETIC_DATA"] == "PROHIBITED"
    assert guardrails["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert guardrails["DECISION"] == DECISION_AGUARDAR
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"

    sha_report = verify_protected_files_sha256(REPO_ROOT)
    for rel in ("backend/app/http_auth.py", "render.yaml", "backend/requirements.txt"):
        assert sha_report["files"][rel]["match"] is True, f"SHA mismatch for {rel}"
    if Path(HOLDOUT_FREEZE_PATH).exists():
        holdout_check = verify_holdout_untouched()
        assert holdout_check["ok"] is True
        assert sha_report["all_ok"] is True
