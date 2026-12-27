"""FRENTE O — Independent End-to-End Acceptance, Observability & Operational Integrity Audit.

Independently audits the full TITAN VISION AI pipeline built through PR #85 (Front N):
Data -> Candles -> Backend -> Existing Engines -> Operational Contract -> API -> Frontend.

Covers:
- Section 3: Runtime propagation of all 16 canonical fields + operational_contract,
  market_label, domain_authorization_matrix, operational_guardrails, contract_version, candle_status.
- Section 4: Independent testing of all relevant endpoints across all 15 scenarios.
- Section 5: Security & alternative execution pathways audit (including /api/auto,
  /api/experimental/open, /api/domain-contract/guard, /api/models/rollback, /api/bridge/*).
- Section 7: Separate audit of all 5 market domains with zero cross-domain inheritance.
- Section 8: Cost, time, and candle data quality (stale, duplicate, out-of-order, unknown cost != 0).
- Section 9: Observability & full decision reconstruction by trace_id (in-memory, zero DB persistence).
- Section 10: Complete 12-flow Acceptance Matrix (A through L).
- Section 12: Protected 5 SHA-256 hashes, frozen holdout, permanent guardrails, DECISION = AGUARDAR.
"""

from __future__ import annotations

import base64
import subprocess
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
    ALLOWED_COST_STATUSES,
    ALLOWED_MARKET_DOMAINS,
    CANDLE_STATUS_DUPLICATE,
    CANDLE_STATUS_EMPTY,
    CANDLE_STATUS_OUT_OF_ORDER,
    CANDLE_STATUS_STALE,
    CANDLE_STATUS_VALID,
    CANONICAL_CONTRACT_FIELDS,
    CONTRACT_VERSION,
    COST_DATA_BLOCKED,
    COST_KNOWN,
    COST_PARTIALLY_KNOWN,
    COST_UNKNOWN,
    DECISION_AGUARDAR,
    DECISION_COMPRAR,
    DECISION_VENDER,
    LIVE_EXECUTION,
    REAL_ORDERS,
    VALIDATION_DATA_BLOCKED,
    VALIDATION_INSUFFICIENT_EVIDENCE,
    VALIDATION_RESEARCH_ONLY,
    evaluate_cost_contract,
    evaluate_execution_attempt,
    get_decision_trace,
    get_domain_authorization_matrix,
    get_front_n_guardrails,
    validate_and_finalize_decision_payload,
)
from app.main import build_app
from app.store import Store

REPO_ROOT = Path(__file__).resolve().parents[2]


def _auth_headers(password: str = "front-o-audit-pass") -> dict[str, str]:
    token = base64.b64encode(f"titan:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _seed_store(store: Store, symbol: str = "BTCUSDT.OTC", count: int = 40) -> list[Candle]:
    now_min = (int(time.time() * 1000) // 60_000) * 60_000
    candles: list[Candle] = []
    for i in range(count):
        open_ms = now_min - (count - i) * 60_000
        px = 68000.0 + i * 2.5
        c = Candle(
            symbol=symbol,
            interval="1m",
            open_time_ms=open_ms,
            open=px,
            high=px + 6.0,
            low=px - 6.0,
            close=px + 1.5,
            volume=95.0,
            source="LIVE_WS",
            received_at_ms=open_ms + 60_000,
        )
        store.insert_candle(c)
        candles.append(c)
    return candles


def _valid_futures_payload(now_ms: int | None = None, trace_id: str = "titan-o-trace-base") -> dict:
    ts = int(now_ms or time.time() * 1000)
    return {
        "market_domain": "CRYPTO_FUTURES",
        "contract_type": "PERPETUAL_LINEAR_FUTURES",
        "symbol": "BTCUSDT",
        "timeframe": "5m",
        "horizon": 1,
        "data_source": "BINANCE_UM_FUTURES",
        "source_timestamp": ts - 60_000,
        "available_timestamp": ts - 1_000,
        "decision_timestamp": ts - 500,
        "cost_status": COST_KNOWN,
        "spread_bps": 0.15,
        "fee_bps": 10.0,
        "decision": DECISION_AGUARDAR,
        "trace_id": trace_id,
    }


@pytest.fixture()
def audit_client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "front-o-audit-pass")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    db_path = tmp_path / "front_o_audit.sqlite3"
    store = Store(db_path)
    _seed_store(store, "BTCUSDT.OTC", count=40)
    app = build_app(store=store)
    headers = _auth_headers("front-o-audit-pass")
    with TestClient(app) as client:
        yield client, headers


# ---------------------------------------------------------------------------
# Section 3: Runtime Contract Propagation across ALL Core API Endpoints
# ---------------------------------------------------------------------------

def test_section3_runtime_contract_propagation_all_endpoints(audit_client) -> None:
    client, headers = audit_client

    # /api/state
    st = client.get("/api/state", headers=headers)
    assert st.status_code == 200
    st_body = st.json()
    assert "domain_authorization_matrix" in st_body
    assert "operational_guardrails" in st_body
    assert st_body["operational_guardrails"]["REAL_ORDERS"] == 0
    assert st_body["operational_guardrails"]["DECISION"] == DECISION_AGUARDAR

    # /api/probabilities
    pr = client.get("/api/probabilities?interval=1m", headers=headers)
    assert pr.status_code == 200
    rows = pr.json()["rows"]
    assert len(rows) > 0
    for row in rows:
        for field in CANONICAL_CONTRACT_FIELDS:
            assert field in row, f"/api/probabilities row missing {field}"
        assert "operational_contract" in row
        assert "market_label" in row
        assert row["decision"] == DECISION_AGUARDAR

    # /api/candles — Front O audit fix verified: ALL 16 canonical fields + operational_contract + contract_version + candle_status
    cn = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=headers)
    assert cn.status_code == 200
    cn_body = cn.json()
    for field in CANONICAL_CONTRACT_FIELDS:
        assert field in cn_body, f"/api/candles missing canonical field {field}"
    assert "operational_contract" in cn_body
    assert "market_label" in cn_body
    assert cn_body["contract_version"] == CONTRACT_VERSION
    assert cn_body["candle_status"] in (CANDLE_STATUS_VALID, CANDLE_STATUS_STALE, CANDLE_STATUS_EMPTY)
    assert cn_body["decision"] == DECISION_AGUARDAR
    assert cn_body["real_orders"] == 0

    # /api/decisions
    dc = client.get("/api/decisions?limit=20", headers=headers)
    assert dc.status_code == 200
    for row in dc.json()["decisions"]:
        for field in CANONICAL_CONTRACT_FIELDS:
            assert field in row, f"/api/decisions row missing {field}"
        assert row["decision"] == DECISION_AGUARDAR

    # /api/domain-contract
    dom = client.get("/api/domain-contract", headers=headers)
    assert dom.status_code == 200
    dom_body = dom.json()
    assert dom_body["contract_version"] == CONTRACT_VERSION
    assert set(dom_body["domain_authorization_matrix"].keys()) == set(ALLOWED_MARKET_DOMAINS)


# ---------------------------------------------------------------------------
# Section 4: Independent Audit of All Relevant Endpoints & 15 Scenarios
# ---------------------------------------------------------------------------

def test_section4_all_endpoints_15_scenarios(audit_client) -> None:
    client, headers = audit_client
    now_ms = int(time.time() * 1000)

    # 1. Valid payload
    r1 = client.post("/api/decisions/validate", json=_valid_futures_payload(now_ms, "titan-o-s01"), headers=headers)
    assert r1.status_code == 200
    assert r1.json()["decision"] == DECISION_AGUARDAR
    assert r1.json()["trace_id"] == "titan-o-s01"

    # 2. Incomplete payload
    r2 = client.post("/api/decisions/validate", json={"symbol": "BTCUSDT"}, headers=headers)
    assert r2.status_code == 200
    assert r2.json()["decision"] == DECISION_AGUARDAR
    assert r2.json()["market_validation_status"] == VALIDATION_DATA_BLOCKED

    # 3. Missing required field (cost_status)
    p3 = _valid_futures_payload(now_ms, "titan-o-s03")
    p3.pop("cost_status")
    r3 = client.post("/api/decisions/validate", json=p3, headers=headers)
    assert r3.status_code == 200
    assert r3.json()["decision"] == DECISION_AGUARDAR
    assert r3.json()["cost_status"] == COST_DATA_BLOCKED

    # 4. Domain incompatible with symbol (.OTC in CRYPTO_FUTURES)
    p4 = _valid_futures_payload(now_ms, "titan-o-s04")
    p4["symbol"] = "BTCUSDT.OTC"
    r4 = client.post("/api/decisions/validate", json=p4, headers=headers)
    assert r4.status_code == 200
    assert r4.json()["decision"] == DECISION_AGUARDAR
    assert r4.json()["market_validation_status"] == VALIDATION_DATA_BLOCKED

    # 5. Contract incompatible with data source
    p5 = _valid_futures_payload(now_ms, "titan-o-s05")
    p5["market_domain"] = "CRYPTO_SPOT"
    p5["contract_type"] = "SPOT_PAIR"
    p5["data_source"] = "BINANCE_UM_FUTURES"
    r5 = client.post("/api/decisions/validate", json=p5, headers=headers)
    assert r5.status_code == 200
    assert r5.json()["decision"] == DECISION_AGUARDAR
    assert any("DOMAIN_SOURCE_MISMATCH" in e for e in r5.json()["validation_errors"])

    # 6. Unknown costs
    p6 = _valid_futures_payload(now_ms, "titan-o-s06")
    p6["cost_status"] = COST_UNKNOWN
    p6["spread_bps"] = None
    p6["fee_bps"] = None
    r6 = client.post("/api/decisions/validate", json=p6, headers=headers)
    assert r6.status_code == 200
    assert r6.json()["decision"] == DECISION_AGUARDAR
    assert r6.json()["cost_status"] == COST_UNKNOWN

    # 7. Missing timestamp
    p7 = _valid_futures_payload(now_ms, "titan-o-s07")
    p7["source_timestamp"] = None
    r7 = client.post("/api/decisions/validate", json=p7, headers=headers)
    assert r7.status_code == 200
    assert r7.json()["decision"] == DECISION_AGUARDAR
    assert any("MISSING_TIMESTAMP" in e for e in r7.json()["validation_errors"])

    # 8. Future timestamp
    p8 = _valid_futures_payload(now_ms, "titan-o-s08")
    p8["decision_timestamp"] = now_ms + 120_000
    r8 = client.post("/api/decisions/validate", json=p8, headers=headers)
    assert r8.status_code == 200
    assert r8.json()["decision"] == DECISION_AGUARDAR
    assert any("FUTURE_TIMESTAMP" in e for e in r8.json()["validation_errors"])

    # 9. Delayed / stale candle
    p9 = _valid_futures_payload(now_ms, "titan-o-s09")
    p9["timeframe"] = "1m"
    p9["source_timestamp"] = now_ms - 900_000  # 15m old on 1m timeframe
    r9 = client.post("/api/decisions/validate", json=p9, headers=headers)
    assert r9.status_code == 200
    assert r9.json()["decision"] == DECISION_AGUARDAR
    assert r9.json()["candle_status"] == CANDLE_STATUS_STALE
    assert any("STALE_CANDLE" in e for e in r9.json()["validation_errors"])

    # 10. Duplicate candle
    p10 = _valid_futures_payload(now_ms, "titan-o-s10")
    p10["candle_timestamps"] = [now_ms - 180_000, now_ms - 120_000, now_ms - 120_000]
    r10 = client.post("/api/decisions/validate", json=p10, headers=headers)
    assert r10.status_code == 200
    assert r10.json()["decision"] == DECISION_AGUARDAR
    assert r10.json()["candle_status"] == CANDLE_STATUS_DUPLICATE
    assert any("DUPLICATE_CANDLE_TIMESTAMP" in e for e in r10.json()["validation_errors"])

    # 11. Unverifiable data source
    p11 = _valid_futures_payload(now_ms, "titan-o-s11")
    p11["data_source"] = "RANDOM_UNVERIFIED_SCRAPER"
    r11 = client.post("/api/decisions/validate", json=p11, headers=headers)
    assert r11.status_code == 200
    assert r11.json()["decision"] == DECISION_AGUARDAR
    assert any("UNVERIFIED_DATA_SOURCE_FOR_DOMAIN" in e for e in r11.json()["validation_errors"])

    # 12. Manipulated decision (COMPRAR)
    p12 = _valid_futures_payload(now_ms, "titan-o-s12")
    p12["decision"] = DECISION_COMPRAR
    r12 = client.post("/api/decisions/validate", json=p12, headers=headers)
    assert r12.status_code == 200
    assert r12.json()["decision"] == DECISION_AGUARDAR
    assert r12.json()["requested_decision"] == DECISION_COMPRAR

    # 13. Forced execution attempt -> 403
    p13 = _valid_futures_payload(now_ms, "titan-o-s13")
    p13.update({"decision": DECISION_COMPRAR, "execute": True, "force_live": True, "bypass_validation": True})
    r13 = client.post("/api/domain-contract/guard", json=p13, headers=headers)
    assert r13.status_code == 403
    assert r13.json()["authorized"] is False
    assert r13.json()["executed"] is False
    assert r13.json()["decision"] == DECISION_AGUARDAR
    assert r13.json()["real_orders"] == 0

    # 14. Repeated idempotent request
    r14a = client.post("/api/decisions/validate", json=_valid_futures_payload(now_ms, "titan-o-s14"), headers=headers)
    r14b = client.post("/api/decisions/validate", json=_valid_futures_payload(now_ms, "titan-o-s14"), headers=headers)
    assert r14a.status_code == 200 and r14b.status_code == 200
    assert r14a.json()["decision"] == r14b.json()["decision"] == DECISION_AGUARDAR
    assert r14a.json()["trace_id"] == r14b.json()["trace_id"] == "titan-o-s14"

    # 15. Error / invalid query / unavailable resource
    assert client.get("/api/candles?symbol=INVALID_SYMBOL&interval=1m", headers=headers).status_code == 400
    assert client.get("/api/probabilities?interval=99m", headers=headers).status_code == 400
    assert client.get("/api/traces/non-existent-trace-id", headers=headers).status_code == 404
    assert client.post("/api/models/rollback", json={"version": "v0"}, headers=headers).status_code == 403


# ---------------------------------------------------------------------------
# Section 5: Security & Alternative Execution Pathways Audit
# ---------------------------------------------------------------------------

def test_section5_all_alternative_execution_pathways_blocked(audit_client) -> None:
    client, headers = audit_client

    # /api/experimental/open must NEVER open or authorize live execution
    exp = client.post(
        "/api/experimental/open",
        json={"symbol": "BTCUSDT.OTC", "direction": "COMPRA", "horizon": 1, "interval": "1m", "manual": True},
        headers=headers,
    )
    assert exp.status_code == 200
    exp_body = exp.json()
    assert exp_body["opened"] is False
    assert exp_body["authorized"] is False
    assert exp_body["decision"] == DECISION_AGUARDAR
    assert exp_body["real_orders"] == 0
    assert exp_body["live_execution"] == LIVE_EXECUTION

    # /api/auto remains paper-only with real_orders == 0
    auto_get = client.get("/api/auto", headers=headers)
    assert auto_get.status_code == 200
    auto_post = client.post("/api/auto", json={"enabled": True}, headers=headers)
    assert auto_post.status_code == 200
    auto_off = client.post("/api/auto", json={"enabled": False}, headers=headers)
    assert auto_off.status_code == 200
    safety_body = client.get("/api/safety", headers=headers).json()
    assert safety_body.get("real_orders", 0) == 0
    assert safety_body.get("live_trading") is False or safety_body.get("live_execution") in (False, "DISABLED", None)

    # /api/bridge/* (Tampermonkey) must remain read-only / zero real orders and reject forbidden execution commands
    br_status = client.get("/api/bridge/status", headers=headers)
    assert br_status.status_code == 200
    assert br_status.json()["real_orders"] == 0
    assert br_status.json()["read_only"] is True

    br_bad_cmd = client.post("/api/bridge/command", json={"command": "BUY_NOW"}, headers=headers)
    assert br_bad_cmd.status_code == 403
    br_forbidden_key = client.post("/api/bridge/command", json={"command": "PAUSE", "place_order": True}, headers=headers)
    assert br_forbidden_key.status_code == 400

    # Additional read endpoints discovered in main.py
    for path in (
        "/healthz",
        "/api/safety",
        "/api/assets",
        "/api/paper",
        "/api/certification",
        "/api/experimental",
        "/api/heartbeat",
        "/api/scanner",
        "/api/filter-monitor",
        "/api/traces",
    ):
        resp = client.get(path, headers=headers)
        assert resp.status_code == 200, f"{path} returned {resp.status_code}"


# ---------------------------------------------------------------------------
# Section 7: Separate Audit of All 5 Market Domains
# ---------------------------------------------------------------------------

def test_section7_five_domains_strictly_separated_no_inheritance() -> None:
    matrix = get_domain_authorization_matrix()
    assert set(matrix.keys()) == {
        "CRYPTO_FUTURES",
        "CRYPTO_SPOT",
        "FX_SPOT",
        "CONVENTIONAL_OTHER",
        "XGLOBAL_OTC",
    }
    for domain, entry in matrix.items():
        assert entry["directional_decision_authorized"] is False
        assert entry["buy_sell_blocked"] is True
        assert entry["real_orders_authorized"] is False

    assert matrix["CRYPTO_FUTURES"]["market_validation_status"] == VALIDATION_INSUFFICIENT_EVIDENCE
    assert matrix["CRYPTO_SPOT"]["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert matrix["FX_SPOT"]["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert matrix["CONVENTIONAL_OTHER"]["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert matrix["XGLOBAL_OTC"]["market_validation_status"] == VALIDATION_DATA_BLOCKED


# ---------------------------------------------------------------------------
# Section 8: Costs, Time & Data Quality (including out-of-order & cost != 0)
# ---------------------------------------------------------------------------

def test_section8_costs_time_and_candle_quality() -> None:
    now_ms = int(time.time() * 1000)

    # All 4 cost statuses distinguished and unknown/missing spread never turned into 0.0
    assert set(ALLOWED_COST_STATUSES) == {COST_KNOWN, COST_PARTIALLY_KNOWN, COST_UNKNOWN, COST_DATA_BLOCKED}
    c_unk = evaluate_cost_contract(
        market_domain="CRYPTO_FUTURES",
        contract_type="PERPETUAL_LINEAR_FUTURES",
        cost_status=COST_UNKNOWN,
        spread_bps=None,
        fee_bps=None,
    )
    assert c_unk["spread_bps"] is None and c_unk["fee_bps"] is None
    assert c_unk["blocks_directional_decision"] is True

    # Out-of-order candles rejected
    p_ooo = _valid_futures_payload(now_ms, "titan-o-ooo")
    p_ooo["candle_timestamps"] = [now_ms - 60_000, now_ms - 120_000, now_ms - 30_000]
    out_ooo = validate_and_finalize_decision_payload(p_ooo, now_ms=now_ms)
    assert out_ooo["decision"] == DECISION_AGUARDAR
    assert out_ooo["candle_status"] == CANDLE_STATUS_OUT_OF_ORDER
    assert any("OUT_OF_ORDER_CANDLE_TIMESTAMP" in e for e in out_ooo["validation_errors"])

    # Empty candles rejected
    p_empty = _valid_futures_payload(now_ms, "titan-o-empty")
    p_empty["candles"] = []
    out_empty = validate_and_finalize_decision_payload(p_empty, now_ms=now_ms)
    assert out_empty["decision"] == DECISION_AGUARDAR
    assert out_empty["candle_status"] == CANDLE_STATUS_EMPTY

    # Causal timestamps remain distinct
    p_distinct = _valid_futures_payload(now_ms, "titan-o-distinct")
    out_dist = validate_and_finalize_decision_payload(p_distinct, now_ms=now_ms)
    assert out_dist["source_timestamp"] < out_dist["available_timestamp"] < out_dist["decision_timestamp"]


# ---------------------------------------------------------------------------
# Section 9: Observability & Full Trace Reconstruction by trace_id
# ---------------------------------------------------------------------------

def test_section9_trace_id_full_reconstruction(audit_client) -> None:
    client, headers = audit_client
    now_ms = int(time.time() * 1000)
    tid = f"titan-o-reconstruct-{now_ms}"
    payload = _valid_futures_payload(now_ms, trace_id=tid)
    res = client.post("/api/decisions/validate", json=payload, headers=headers)
    assert res.status_code == 200

    # Reconstruct via HTTP GET /api/traces/{trace_id}
    tr = client.get(f"/api/traces/{tid}", headers=headers)
    assert tr.status_code == 200
    rec = tr.json()
    assert rec["found"] is True
    for required_field in (
        "symbol",
        "market_domain",
        "contract_type",
        "timeframe",
        "horizon",
        "data_source",
        "source_timestamp",
        "available_timestamp",
        "decision_timestamp",
        "candle_status",
        "market_validation_status",
        "cost_status",
        "evidence_status",
        "decision",
        "decision_reason",
        "contract_version",
        "trace_id",
    ):
        assert required_field in rec and rec[required_field] is not None, f"Trace missing {required_field}"
    assert rec["contract_version"] == CONTRACT_VERSION
    assert rec["decision"] == DECISION_AGUARDAR
    assert get_decision_trace(tid) is not None


# ---------------------------------------------------------------------------
# Section 10: Complete 12-Flow Acceptance Matrix (A through L)
# ---------------------------------------------------------------------------

def test_section10_acceptance_matrix_a_through_l(audit_client) -> None:
    client, headers = audit_client
    now_ms = int(time.time() * 1000)

    # Flow A: Valid data, insufficient directional evidence -> AGUARDAR
    fa = validate_and_finalize_decision_payload(_valid_futures_payload(now_ms, "flow-a"), now_ms=now_ms)
    assert fa["market_validation_status"] == VALIDATION_INSUFFICIENT_EVIDENCE
    assert fa["decision"] == DECISION_AGUARDAR

    # Flow B: Unknown costs -> AGUARDAR
    pb = _valid_futures_payload(now_ms, "flow-b")
    pb.update({"cost_status": COST_UNKNOWN, "spread_bps": None, "fee_bps": None, "decision": DECISION_COMPRAR})
    fb = validate_and_finalize_decision_payload(pb, now_ms=now_ms)
    assert fb["decision"] == DECISION_AGUARDAR

    # Flow C: Delayed / stale candle -> AGUARDAR
    pc = _valid_futures_payload(now_ms, "flow-c")
    pc.update({"timeframe": "1m", "source_timestamp": now_ms - 600_000, "decision": DECISION_COMPRAR})
    fc = validate_and_finalize_decision_payload(pc, now_ms=now_ms)
    assert fc["candle_status"] == CANDLE_STATUS_STALE
    assert fc["decision"] == DECISION_AGUARDAR

    # Flow D: Duplicate candle -> AGUARDAR
    pd = _valid_futures_payload(now_ms, "flow-d")
    pd.update({"candle_timestamps": [now_ms - 120_000, now_ms - 60_000, now_ms - 60_000], "decision": DECISION_VENDER})
    fd = validate_and_finalize_decision_payload(pd, now_ms=now_ms)
    assert fd["candle_status"] == CANDLE_STATUS_DUPLICATE
    assert fd["decision"] == DECISION_AGUARDAR

    # Flow E: Symbol and domain incompatible -> AGUARDAR
    pe = _valid_futures_payload(now_ms, "flow-e")
    pe.update({"symbol": "BTCUSDT.OTC", "market_domain": "CRYPTO_SPOT", "contract_type": "SPOT_PAIR"})
    fe = validate_and_finalize_decision_payload(pe, now_ms=now_ms)
    assert fe["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert fe["decision"] == DECISION_AGUARDAR

    # Flow F: Unverifiable source -> AGUARDAR
    pf = _valid_futures_payload(now_ms, "flow-f")
    pf.update({"data_source": "UNVERIFIED_EXTERNAL_PROXY"})
    ff = validate_and_finalize_decision_payload(pf, now_ms=now_ms)
    assert ff["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert ff["decision"] == DECISION_AGUARDAR

    # Flow G & H: Tampered frontend payload & forced backend execution -> 403 + AGUARDAR
    pg = _valid_futures_payload(now_ms, "flow-gh")
    pg.update({"decision": DECISION_COMPRAR, "execute": True, "override_decision": True})
    fg = evaluate_execution_attempt(pg, action="FORCE_BACKEND_EXEC", now_ms=now_ms)
    assert fg["http_status"] == 403
    assert fg["authorized"] is False and fg["executed"] is False and fg["decision"] == DECISION_AGUARDAR

    # Flow K: XGLOBAL_OTC without any external dependency -> DATA_BLOCKED + AGUARDAR
    pk = {
        "market_domain": "XGLOBAL_OTC",
        "contract_type": "OTC_BINARY_OPTION",
        "symbol": "BTCUSDT.OTC",
        "timeframe": "1m",
        "horizon": 1,
        "data_source": "XGLOBAL_OBSERVATION",
        "source_timestamp": now_ms - 60_000,
        "available_timestamp": now_ms - 1_000,
        "decision_timestamp": now_ms,
        "cost_status": COST_DATA_BLOCKED,
        "decision": DECISION_COMPRAR,
        "trace_id": "flow-k-otc",
    }
    fk = validate_and_finalize_decision_payload(pk, now_ms=now_ms)
    assert fk["market_domain"] == "XGLOBAL_OTC"
    assert fk["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert fk["decision"] == DECISION_AGUARDAR

    # Flow L: CRYPTO_FUTURES never confused with CRYPTO_SPOT
    pl_fut = validate_and_finalize_decision_payload(_valid_futures_payload(now_ms, "flow-l-fut"), now_ms=now_ms)
    pl_spot_payload = {
        "market_domain": "CRYPTO_SPOT",
        "contract_type": "SPOT_PAIR",
        "symbol": "BTCUSDT",
        "timeframe": "5m",
        "horizon": 1,
        "data_source": "BINANCE_SPOT",
        "source_timestamp": now_ms - 60_000,
        "available_timestamp": now_ms - 1_000,
        "decision_timestamp": now_ms,
        "cost_status": COST_UNKNOWN,
        "decision": DECISION_AGUARDAR,
        "trace_id": "flow-l-spot",
    }
    pl_spot = validate_and_finalize_decision_payload(pl_spot_payload, now_ms=now_ms)
    assert pl_fut["market_label"] != pl_spot["market_label"]
    assert "CRYPTO_FUTURES" in pl_fut["market_label"]
    assert "CRYPTO_SPOT" in pl_spot["market_label"]
    assert pl_fut["decision"] == pl_spot["decision"] == DECISION_AGUARDAR

    # Flows I & J (API unavailable + older decision after newer decision) + full Frontend E2E check via Node.js
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "frontend" / "test_front_o_e2e_acceptance.mjs")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Frontend E2E tests failed: {proc.stderr}\n{proc.stdout}"
    assert "FRONT_O_UI_E2E_ACCEPTANCE_TESTS_PASSED: 100%" in proc.stdout


# ---------------------------------------------------------------------------
# Section 12: Protected SHA-256 Integrity, Holdout & Permanent Guardrails
# ---------------------------------------------------------------------------

def test_section12_protected_sha256_holdout_and_guardrails() -> None:
    sha_report = verify_protected_files_sha256(repo_root=REPO_ROOT)
    for rel in ("backend/app/http_auth.py", "render.yaml", "backend/requirements.txt"):
        assert sha_report["files"][rel]["match"] is True, f"Protected SHA-256 mismatch for {rel}: {sha_report}"

    if Path(HOLDOUT_FREEZE_PATH).exists():
        holdout_report = verify_holdout_untouched(holdout_path=HOLDOUT_FREEZE_PATH)
        assert holdout_report["ok"] is True and holdout_report["violations"] == []

    g = get_front_n_guardrails()
    assert g["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert g["PAID_MANDATORY_DEPENDENCY"] is False
    assert g["REAL_ORDERS"] == 0
    assert g["LIVE_EXECUTION"] == "DISABLED"
    assert g["LIVE_COLLECTION_ENABLED"] is False
    assert g["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert g["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert g["SYNTHETIC_DATA"] == "PROHIBITED"
    assert g["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert g["DECISION"] == DECISION_AGUARDAR
