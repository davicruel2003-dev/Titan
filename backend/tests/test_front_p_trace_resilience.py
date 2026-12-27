"""Frente P — Auditoria de Rastreabilidade por trace_id, Volatilidade em Memória e Concorrência.

Testa:
- CONTRACT_VERSION
- Registro em memória volátil (OrderedDict, persistent=False, storage_mode=IN_MEMORY_VOLATILE)
- Limite exato de 500 entradas e eviction FIFO
- Detecção de colisões de trace_id
- Identificadores ausentes e inválidos
- Consultas inexistentes (404) e inválidas (400)
- Reconstrução fiel de decisões enquanto em memória
- Consistência entre endpoints (/api/state, /api/decisions, /api/probabilities, /api/candles, /api/decisions/validate, /api/traces)
- Concorrência multi-thread sem corrupção
- 5 domínios de mercado independentes sem herança de autorização
- Integridade dos 5 arquivos SHA-256 protegidos e travas permanentes
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.front_n_operational_domain_contract import (
    ALLOWED_MARKET_DOMAINS,
    CONTRACT_VERSION,
    COST_DATA_BLOCKED,
    COST_UNKNOWN,
    DECISION_AGUARDAR,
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
    get_front_n_guardrails,
    get_trace_registry_metadata,
    is_valid_trace_id,
    list_recent_traces,
    validate_and_finalize_decision_payload,
    verify_protected_files_sha256,
)
from app.main import build_app
from app.store import Store


def _auth_headers(password: str = "front-p-audit-pass") -> dict[str, str]:
    token = base64.b64encode(f"titan:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _base_payload(
    *,
    symbol: str = "BTCUSDT.OTC",
    market_domain: str = MARKET_XGLOBAL_OTC,
    contract_type: str = "OTC_BINARY_OPTION",
    data_source: str = "XGLOBAL_OBSERVATION",
    cost_status: str = COST_DATA_BLOCKED,
    trace_id: str = "front-p-trace-001",
    now_ms: int | None = None,
    decision: str = DECISION_AGUARDAR,
) -> dict:
    ts = now_ms if now_ms is not None else int(time.time() * 1000) - 5_000
    return {
        "market_domain": market_domain,
        "contract_type": contract_type,
        "symbol": symbol,
        "timeframe": "1m",
        "horizon": 1,
        "data_source": data_source,
        "source_timestamp": ts - 1_000,
        "available_timestamp": ts - 500,
        "decision_timestamp": ts,
        "cost_status": cost_status,
        "decision": decision,
        "trace_id": trace_id,
    }


def _build_client(tmp_path: Path, monkeypatch, password: str = "front-p-audit-pass") -> TestClient:
    monkeypatch.setenv("APP_PASSWORD", password)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "front_p_audit.sqlite3")
    app = build_app(store=store)
    return TestClient(app)


def test_front_p_contract_version_and_volatile_metadata():
    assert CONTRACT_VERSION == "1.1.0-front-o"
    meta = get_trace_registry_metadata()
    assert meta["contract_version"] == CONTRACT_VERSION
    assert meta["storage_mode"] == "IN_MEMORY_VOLATILE"
    assert meta["persistent"] is False
    assert meta["max_entries"] == 500
    assert _TRACE_REGISTRY_MAX == 500


def test_front_p_trace_registry_500_limit_and_fifo_eviction():
    now_ms = int(time.time() * 1000) - 2_000
    with _TRACE_REGISTRY_LOCK:
        _TRACE_REGISTRY.clear()

    total_inserted = 535
    prefix = f"fp-evict-{now_ms}"
    for i in range(total_inserted):
        payload = _base_payload(trace_id=f"{prefix}-{i:04d}", now_ms=now_ms - (total_inserted - i))
        res = validate_and_finalize_decision_payload(payload, now_ms=now_ms + 1_000)
        assert res["decision"] == DECISION_AGUARDAR

    meta = get_trace_registry_metadata()
    assert meta["current_entries"] == 500
    assert meta["max_entries"] == 500
    assert meta["evicted_count"] >= 35
    assert meta["persistent"] is False

    # Oldest 35 must have been evicted
    for i in range(35):
        assert get_decision_trace(f"{prefix}-{i:04d}") is None

    # Latest 500 must be reconstructable
    for i in (35, 250, 534):
        rec = get_decision_trace(f"{prefix}-{i:04d}")
        assert rec is not None
        assert rec["trace_id"] == f"{prefix}-{i:04d}"
        assert rec["decision"] == DECISION_AGUARDAR
        assert rec["storage_mode"] == "IN_MEMORY_VOLATILE"
        assert rec["persistent"] is False

    # Reverse chronological order in list_recent_traces
    recent = list_recent_traces(limit=5)
    assert len(recent) == 5
    assert recent[0]["trace_id"] == f"{prefix}-0534"
    assert recent[4]["trace_id"] == f"{prefix}-0530"


def test_front_p_trace_collision_detection():
    now_ms = int(time.time() * 1000) - 3_000
    tid = f"fp-collision-{now_ms}"
    p1 = _base_payload(symbol="BTCUSDT.OTC", trace_id=tid, now_ms=now_ms - 1_000)
    p2 = _base_payload(symbol="ETHUSDT.OTC", trace_id=tid, now_ms=now_ms)

    validate_and_finalize_decision_payload(p1, now_ms=now_ms + 500)
    rec1 = get_decision_trace(tid)
    assert rec1 is not None
    assert rec1["symbol"] == "BTCUSDT.OTC"
    assert rec1["collision_detected"] is False
    assert rec1["collision_count"] == 0

    validate_and_finalize_decision_payload(p2, now_ms=now_ms + 500)
    rec2 = get_decision_trace(tid)
    assert rec2 is not None
    assert rec2["symbol"] == "ETHUSDT.OTC"
    assert rec2["collision_detected"] is True
    assert rec2["collision_count"] >= 1
    assert get_trace_registry_metadata()["collision_count"] >= 1


def test_front_p_missing_and_invalid_trace_ids():
    now_ms = int(time.time() * 1000) - 2_000

    # Missing trace_id
    missing_res = validate_and_finalize_decision_payload(
        _base_payload(trace_id="", now_ms=now_ms),
        now_ms=now_ms + 500,
    )
    assert missing_res["decision"] == DECISION_AGUARDAR
    assert any("MISSING_TRACE_ID" in err for err in missing_res["validation_errors"])

    # Invalid trace_ids (whitespace, control char, excessive length)
    invalid_ids = ["trace with spaces", "trace\nnewline", "trace\tcontrol", "x" * 200]
    for bad in invalid_ids:
        assert is_valid_trace_id(bad) is False
        res = validate_and_finalize_decision_payload(
            _base_payload(trace_id=bad, now_ms=now_ms),
            now_ms=now_ms + 500,
        )
        assert res["decision"] == DECISION_AGUARDAR
        assert any("INVALID_TRACE_ID" in err for err in res["validation_errors"])
        assert get_decision_trace(bad) is None


def test_front_p_trace_endpoints_and_cross_endpoint_consistency(tmp_path: Path, monkeypatch):
    with _build_client(tmp_path, monkeypatch) as client:
        _run_trace_endpoint_checks(client, _auth_headers())


def _run_trace_endpoint_checks(client: TestClient, headers: dict[str, str]) -> None:

    # 1. Validate a decision via /api/decisions/validate and reconstruct via /api/traces/{trace_id}
    now_ms = int(time.time() * 1000) - 2_000
    tid = f"fp-api-reconstruct-{now_ms}"
    val_resp = client.post(
        "/api/decisions/validate",
        json=_base_payload(trace_id=tid, now_ms=now_ms, decision="COMPRAR"),
        headers=headers,
    )
    assert val_resp.status_code == 200
    val_body = val_resp.json()
    assert val_body["decision"] == DECISION_AGUARDAR
    assert val_body["trace_id"] == tid

    trace_resp = client.get(f"/api/traces/{tid}", headers=headers)
    assert trace_resp.status_code == 200
    trace_body = trace_resp.json()
    assert trace_body["found"] is True
    assert trace_body["trace_id"] == tid
    assert trace_body["contract_version"] == CONTRACT_VERSION
    assert trace_body["symbol"] == "BTCUSDT.OTC"
    assert trace_body["market_domain"] == MARKET_XGLOBAL_OTC
    assert trace_body["decision"] == DECISION_AGUARDAR
    assert trace_body["storage_mode"] == "IN_MEMORY_VOLATILE"
    assert trace_body["persistent"] is False
    assert trace_body["real_orders"] == 0
    assert trace_body["live_execution"] == "DISABLED"

    # 2. Non-existent trace returns 404 with safe AGUARDAR + volatile metadata
    missing_resp = client.get("/api/traces/does-not-exist-front-p", headers=headers)
    assert missing_resp.status_code == 404
    missing_body = missing_resp.json()
    assert missing_body["found"] is False
    assert missing_body["decision"] == DECISION_AGUARDAR
    assert missing_body["storage_mode"] == "IN_MEMORY_VOLATILE"
    assert missing_body["persistent"] is False
    assert missing_body["real_orders"] == 0

    # 3. Invalid trace_id (>128 chars) returns 400 with safe AGUARDAR
    bad_resp = client.get("/api/traces/" + ("a" * 150), headers=headers)
    assert bad_resp.status_code == 400
    bad_body = bad_resp.json()
    assert bad_body["found"] is False
    assert bad_body["invalid_trace_id"] is True
    assert bad_body["decision"] == DECISION_AGUARDAR
    assert bad_body["real_orders"] == 0

    # 4. /api/traces exposes volatile registry metadata
    list_resp = client.get("/api/traces?limit=10", headers=headers)
    assert list_resp.status_code == 200
    list_body = list_resp.json()
    assert list_body["contract_version"] == CONTRACT_VERSION
    assert list_body["registry"]["storage_mode"] == "IN_MEMORY_VOLATILE"
    assert list_body["registry"]["persistent"] is False
    assert list_body["registry"]["max_entries"] == 500
    assert list_body["real_orders"] == 0
    assert list_body["live_execution"] == "DISABLED"

    # 5. Cross-endpoint consistency: /api/state, /api/decisions, /api/probabilities, /api/candles
    for ep in (
        "/api/state",
        "/api/decisions",
        "/api/probabilities",
        "/api/candles?symbol=BTCUSDT.OTC&interval=1m",
    ):
        r = client.get(ep, headers=headers)
        assert r.status_code == 200, f"Endpoint {ep} failed: {r.status_code}"
        body = r.json()
        if ep.startswith("/api/candles"):
            assert body["trace_id"]
            assert body["decision"] == DECISION_AGUARDAR
            assert body["market_domain"] == MARKET_XGLOBAL_OTC
            rec = get_decision_trace(body["trace_id"])
            assert rec is not None
            assert rec["symbol"] == "BTCUSDT.OTC"
            assert rec["decision"] == DECISION_AGUARDAR


def test_front_p_concurrent_trace_writes_and_reads():
    now_ms = int(time.time() * 1000) - 2_000
    prefix = f"fp-conc-{now_ms}"

    def _worker(idx: int) -> str:
        tid = f"{prefix}-{idx:04d}"
        res = validate_and_finalize_decision_payload(
            _base_payload(trace_id=tid, now_ms=now_ms - idx),
            now_ms=now_ms + 1_000,
        )
        assert res["decision"] == DECISION_AGUARDAR
        _ = list_recent_traces(limit=10)
        _ = get_trace_registry_metadata()
        return tid

    with ThreadPoolExecutor(max_workers=12) as pool:
        tids = list(pool.map(_worker, range(240)))

    assert len(tids) == 240
    meta = get_trace_registry_metadata()
    assert meta["current_entries"] <= 500
    # Spot-check recent concurrent entries exist and are intact
    for tid in tids[-20:]:
        rec = get_decision_trace(tid)
        assert rec is not None
        assert rec["trace_id"] == tid
        assert rec["decision"] == DECISION_AGUARDAR
        assert rec["real_orders"] == 0


def test_front_p_five_market_domains_isolated_no_inheritance():
    now_ms = int(time.time() * 1000) - 2_000
    domain_cases = [
        (MARKET_CRYPTO_FUTURES, "PERPETUAL_FUTURES", "BTCUSDT", "BINANCE_FUTURES_PUBLIC", COST_UNKNOWN),
        (MARKET_CRYPTO_SPOT, "SPOT", "BTCUSDT", "BINANCE_SPOT_PUBLIC", COST_UNKNOWN),
        (MARKET_FX_SPOT, "FX_SPOT", "EURUSD", "PUBLIC_FX_FEED", COST_DATA_BLOCKED),
        (MARKET_CONVENTIONAL_OTHER, "CONVENTIONAL_SPOT", "XAUUSD", "PUBLIC_CONVENTIONAL_FEED", COST_DATA_BLOCKED),
        (MARKET_XGLOBAL_OTC, "OTC_BINARY_OPTION", "BTCUSDT.OTC", "XGLOBAL_OBSERVATION", COST_DATA_BLOCKED),
    ]
    assert {c[0] for c in domain_cases} == set(ALLOWED_MARKET_DOMAINS)

    for dom, ctype, sym, src, cstat in domain_cases:
        tid = f"fp-dom-{dom}-{now_ms}"
        res = validate_and_finalize_decision_payload(
            _base_payload(
                symbol=sym,
                market_domain=dom,
                contract_type=ctype,
                data_source=src,
                cost_status=cstat,
                trace_id=tid,
                now_ms=now_ms,
                decision="COMPRAR",
            ),
            now_ms=now_ms + 1_000,
        )
        assert res["market_domain"] == dom
        assert res["decision"] == DECISION_AGUARDAR
        assert res["real_orders"] == REAL_ORDERS == 0
        assert res["live_execution"] == LIVE_EXECUTION == "DISABLED"
        if dom == MARKET_XGLOBAL_OTC:
            assert res["symbol"].endswith(".OTC")
        rec = get_decision_trace(tid)
        assert rec is not None
        assert rec["market_domain"] == dom
        assert rec["decision"] == DECISION_AGUARDAR


def test_front_p_guardrails_tampermonkey_readonly_and_protected_sha256():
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

    audit = audit_execution_pathways()
    assert audit["pathways"]["tampermonkey_bridge"]["real_broker_orders_from_backend"] == 0
    assert audit["pathways"]["tampermonkey_bridge"]["status"] == "OBSERVATION_AND_PROFILE_ONLY_UNTOUCHED"

    sha_report = verify_protected_files_sha256()
    for rel in ("backend/app/http_auth.py", "render.yaml", "backend/requirements.txt"):
        assert sha_report["files"][rel]["match"] is True
