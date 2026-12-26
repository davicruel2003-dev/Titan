"""Behavioral & End-to-End Tests for FRENTE N (Operational Domain Contract & UI Safety).

Covers all 22 mandatory behavioral test scenarios (Section 10) plus regression
guards (Section 11) executing the real backend runtime (Hub, FastAPI TestClient,
Candle.to_dict, pre-serialization validator) and real Node.js UI contract tests.
"""

from __future__ import annotations

import base64
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.candles import Candle
from app.front_m_market_domain_transferability import (
    HOLDOUT_FREEZE_PATH,
    audit_titan_codebase_contract,
    build_capability_matrix,
    verify_holdout_untouched,
    verify_protected_files_sha256,
)
from app.front_n_operational_domain_contract import (
    ALLOWED_COST_STATUSES,
    ALLOWED_MARKET_DOMAINS,
    CANONICAL_CONTRACT_FIELDS,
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
    audit_execution_pathways,
    evaluate_cost_contract,
    evaluate_execution_attempt,
    format_market_label,
    get_domain_authorization_matrix,
    get_front_n_guardrails,
    validate_and_finalize_decision_payload,
)
from app.main import build_app
from app.store import Store

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW_MS = int(time.time() * 1000)


def _auth_headers(password: str = "front-n-test-pass") -> dict[str, str]:
    token = base64.b64encode(f"titan:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _base_valid_futures_payload(now_ms: int | None = None) -> dict:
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
        "spread_bps": 0.12,
        "fee_bps": 10.0,
        "decision": DECISION_AGUARDAR,
        "trace_id": "titan-n-trace-001",
    }


def _seed_store_candles(store: Store, symbol: str = "BTCUSDT.OTC", count: int = 45) -> None:
    now_min = (int(time.time() * 1000) // 60_000) * 60_000
    candles = []
    for i in range(count):
        open_ms = now_min - (count - i) * 60_000
        price = 65000.0 + i * 5.0
        candles.append(
            Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=open_ms,
                open=price,
                high=price + 10.0,
                low=price - 10.0,
                close=price + 3.0,
                volume=120.0,
                source="LIVE_WS",
                received_at_ms=open_ms + 60_000,
            )
        )
    for c in candles:
        store.insert_candle(c)


# ---------------------------------------------------------------------------
# Mandatory Behavioral Tests 1..22 (Section 10)
# ---------------------------------------------------------------------------

def test_01_payload_without_market_domain_blocked() -> None:
    payload = _base_valid_futures_payload()
    payload.pop("market_domain")
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("MISSING_MARKET_DOMAIN" in e for e in out["validation_errors"])


def test_02_payload_without_contract_type_blocked() -> None:
    payload = _base_valid_futures_payload()
    payload.pop("contract_type")
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("MISSING_CONTRACT_TYPE" in e for e in out["validation_errors"])


def test_03_payload_without_cost_status_blocked() -> None:
    payload = _base_valid_futures_payload()
    payload.pop("cost_status")
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["cost_status"] == COST_DATA_BLOCKED
    assert any("MISSING_COST_STATUS" in e for e in out["validation_errors"])


def test_04_unknown_market_domain_blocked() -> None:
    payload = _base_valid_futures_payload()
    payload["market_domain"] = "MYSTERY_EXCHANGE_DERIVATIVE"
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("UNKNOWN_MARKET_DOMAIN" in e for e in out["validation_errors"])


def test_05_otc_symbol_without_contract_identification_blocked() -> None:
    payload = _base_valid_futures_payload()
    payload["symbol"] = "BTCUSDT.OTC"
    payload["market_domain"] = "XGLOBAL_OTC"
    payload["data_source"] = "XGLOBAL_OTC_FEED"
    payload["contract_type"] = ""
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("OTC_SYMBOL_WITHOUT_CONTRACT_TYPE" in e or "MISSING_CONTRACT_TYPE" in e for e in out["validation_errors"])


def test_06_otc_symbol_preserved_in_frontend_interface() -> None:
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "frontend" / "test_front_n_ui_contract.mjs")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node UI contract test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert "FRONT_N_UI_CONTRACT_TESTS_PASSED" in proc.stdout

    app_js = (REPO_ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    assert '.replace(".OTC", "")' not in app_js
    assert '.replace("USDT.OTC","")' not in app_js


def test_07_binance_futures_not_transferred_to_spot() -> None:
    payload = _base_valid_futures_payload()
    payload["market_domain"] = "CRYPTO_SPOT"
    payload["contract_type"] = "SPOT_EXCHANGE"
    payload["data_source"] = "BINANCE_UM_FUTURES"
    payload["decision"] = DECISION_COMPRAR
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("DOMAIN_SOURCE_MISMATCH" in e for e in out["validation_errors"])


def test_08_binance_futures_not_transferred_to_otc() -> None:
    payload = _base_valid_futures_payload()
    payload["market_domain"] = "XGLOBAL_OTC"
    payload["contract_type"] = "OTC_BINARY_OPTION"
    payload["symbol"] = "BTCUSDT.OTC"
    payload["data_source"] = "BINANCE_UM_FUTURES"
    payload["decision"] = DECISION_COMPRAR
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("DOMAIN_SOURCE_MISMATCH" in e for e in out["validation_errors"])


def test_09_unknown_costs_block_decision_and_never_become_zero() -> None:
    for status in (COST_UNKNOWN, COST_PARTIALLY_KNOWN, COST_DATA_BLOCKED):
        cost_res = evaluate_cost_contract(
            market_domain="CRYPTO_FUTURES",
            contract_type="PERPETUAL_LINEAR_FUTURES",
            cost_status=status,
            spread_bps=None,
            fee_bps=None,
        )
        assert cost_res["blocks_directional_decision"] is True
        assert cost_res["spread_bps"] is None
        assert cost_res["fee_bps"] is None

        payload = _base_valid_futures_payload()
        payload["cost_status"] = status
        payload["spread_bps"] = None
        payload["fee_bps"] = None
        payload["decision"] = DECISION_COMPRAR
        out = validate_and_finalize_decision_payload(payload)
        assert out["decision"] == DECISION_AGUARDAR
        assert out["cost_status"] == status
        assert out["spread_bps"] is None
        assert out["fee_bps"] is None


def test_10_spread_from_another_market_rejected() -> None:
    cost_res = evaluate_cost_contract(
        market_domain="XGLOBAL_OTC",
        contract_type="OTC_BINARY_OPTION",
        cost_status=COST_KNOWN,
        spread_bps=0.25,
        fee_bps=10.0,
        cost_source_domain="CRYPTO_FUTURES",
        cost_source_contract="PERPETUAL_LINEAR_FUTURES",
    )
    assert cost_res["blocks_directional_decision"] is True
    assert cost_res["cost_status"] == COST_DATA_BLOCKED
    assert any("CROSS_MARKET_COST_REUSE" in e for e in cost_res["errors"])
    assert any("CROSS_CONTRACT_COST_REUSE" in e for e in cost_res["errors"])


def test_11_research_only_blocks_authorization() -> None:
    payload = _base_valid_futures_payload()
    payload["market_validation_status"] = VALIDATION_RESEARCH_ONLY
    payload["decision"] = DECISION_COMPRAR
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] != "VALIDATED"
    assert out["real_orders"] == 0


def test_12_insufficient_evidence_blocks_authorization() -> None:
    payload = _base_valid_futures_payload()
    payload["market_validation_status"] = VALIDATION_INSUFFICIENT_EVIDENCE
    payload["decision"] = DECISION_VENDER
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] == VALIDATION_INSUFFICIENT_EVIDENCE
    assert "VALIDATION_STATUS_INSUFFICIENT_EVIDENCE" in out["block_reasons"]


def test_13_data_blocked_produces_aguardar() -> None:
    for domain, contract, sym, src in (
        ("FX_SPOT", "FX_SPOT", "EURUSD", "ECB_EUROFXREF"),
        ("CONVENTIONAL_OTHER", "CONVENTIONAL_EXCHANGE", "SPX", "STOOQ"),
        ("XGLOBAL_OTC", "OTC_BINARY_OPTION", "EURUSD.OTC", "XGLOBAL_OTC_FEED"),
    ):
        payload = _base_valid_futures_payload()
        payload.update(
            {
                "market_domain": domain,
                "contract_type": contract,
                "symbol": sym,
                "data_source": src,
                "cost_status": COST_DATA_BLOCKED,
                "decision": DECISION_COMPRAR,
            }
        )
        out = validate_and_finalize_decision_payload(payload)
        assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
        assert out["decision"] == DECISION_AGUARDAR
        assert out["decision_reason"]


def test_14_backend_rejects_ui_bypass_attempts_end_to_end(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("APP_PASSWORD", "front-n-test-pass")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    app = build_app(store=Store(tmp_path / "titan_n.db"))
    with TestClient(app) as client:
        headers = _auth_headers()
        # Attempt 1: Manipulated direct execution payload with bypass flags
        tampered = _base_valid_futures_payload()
        tampered.update(
            {
                "decision": "COMPRAR",
                "execute": True,
                "force_live": True,
                "bypass_validation": True,
                "override_decision": True,
                "market_validation_status": "VALIDATED",
            }
        )
        res = client.post("/api/domain-contract/guard", json=tampered, headers=headers)
        assert res.status_code == 403
        body = res.json()
        assert body["authorized"] is False
        assert body["executed"] is False
        assert body["decision"] == DECISION_AGUARDAR
        assert body["real_orders"] == 0
        assert body["live_execution"] == LIVE_EXECUTION
        assert any("CLIENT_BYPASS_ATTEMPT" in r for r in body["block_reasons"])

        # Attempt 2: Manual forced open via /api/experimental/open
        _seed_store_candles(app.state.hub.store, "BTCUSDT.OTC", 45)
        exp_res = client.post(
            "/api/experimental/open",
            json={
                "symbol": "BTCUSDT.OTC",
                "direction": "COMPRA",
                "horizon": 1,
                "interval": "1m",
                "manual": True,
            },
            headers=headers,
        )
        assert exp_res.status_code == 200
        exp_body = exp_res.json()
        assert exp_body["opened"] is False
        assert exp_body["authorized"] is False
        assert exp_body["decision"] == DECISION_AGUARDAR
        assert exp_body["real_orders"] == 0
        assert exp_body["live_execution"] == "DISABLED"
        assert exp_body["market_domain"] == "XGLOBAL_OTC"
        assert exp_body["contract_type"] == "OTC_BINARY_OPTION"
        assert exp_body["cost_status"] == COST_DATA_BLOCKED


def test_15_decision_without_trace_id_blocked() -> None:
    payload = _base_valid_futures_payload()
    payload["trace_id"] = ""
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("MISSING_TRACE_ID" in e for e in out["validation_errors"])


def test_16_domain_and_data_source_inconsistency_blocked() -> None:
    payload = _base_valid_futures_payload()
    payload["market_domain"] = "FX_SPOT"
    payload["contract_type"] = "FX_SPOT"
    payload["symbol"] = "EURUSD"
    payload["data_source"] = "BINANCE_SPOT"
    out = validate_and_finalize_decision_payload(payload)
    assert out["decision"] == DECISION_AGUARDAR
    assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("DOMAIN_SOURCE_MISMATCH" in e for e in out["validation_errors"])


def test_17_contract_and_symbol_inconsistency_blocked() -> None:
    # .OTC symbol with Futures contract
    p1 = _base_valid_futures_payload()
    p1["symbol"] = "BTCUSDT.OTC"
    out1 = validate_and_finalize_decision_payload(p1)
    assert out1["decision"] == DECISION_AGUARDAR
    assert out1["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("SYMBOL_CONTRACT_MISMATCH" in e for e in out1["validation_errors"])

    # Non-.OTC symbol with OTC binary contract
    p2 = _base_valid_futures_payload()
    p2["symbol"] = "BTCUSDT"
    p2["market_domain"] = "XGLOBAL_OTC"
    p2["contract_type"] = "OTC_BINARY_OPTION"
    p2["data_source"] = "XGLOBAL_OTC_FEED"
    out2 = validate_and_finalize_decision_payload(p2)
    assert out2["decision"] == DECISION_AGUARDAR
    assert out2["market_validation_status"] == VALIDATION_DATA_BLOCKED
    assert any("NON_OTC_SYMBOL_WITH_OTC_CONTRACT" in e for e in out2["validation_errors"])


def test_18_missing_timestamp_blocked() -> None:
    for field in ("source_timestamp", "available_timestamp", "decision_timestamp"):
        payload = _base_valid_futures_payload()
        payload[field] = None
        out = validate_and_finalize_decision_payload(payload)
        assert out["decision"] == DECISION_AGUARDAR
        assert out["market_validation_status"] == VALIDATION_DATA_BLOCKED
        assert any("MISSING_TIMESTAMP" in e for e in out["validation_errors"])


def test_19_invalid_or_future_timestamp_blocked() -> None:
    now_ms = int(time.time() * 1000)
    # Invalid string
    p_bad = _base_valid_futures_payload(now_ms)
    p_bad["source_timestamp"] = "not-a-timestamp"
    out_bad = validate_and_finalize_decision_payload(p_bad, now_ms=now_ms)
    assert out_bad["decision"] == DECISION_AGUARDAR
    assert any("INVALID_TIMESTAMP" in e for e in out_bad["validation_errors"])

    # Future timestamp
    p_future = _base_valid_futures_payload(now_ms)
    p_future["decision_timestamp"] = now_ms + 300_000
    out_future = validate_and_finalize_decision_payload(p_future, now_ms=now_ms)
    assert out_future["decision"] == DECISION_AGUARDAR
    assert any("FUTURE_TIMESTAMP" in e for e in out_future["validation_errors"])

    # Causal violation (decision before source)
    p_causal = _base_valid_futures_payload(now_ms)
    p_causal["available_timestamp"] = p_causal["source_timestamp"] - 10_000
    out_causal = validate_and_finalize_decision_payload(p_causal, now_ms=now_ms)
    assert out_causal["decision"] == DECISION_AGUARDAR
    assert any("CAUSAL_TIMESTAMP_VIOLATION" in e for e in out_causal["validation_errors"])


def test_20_complete_canonical_contract_reaches_frontend_via_real_api(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("APP_PASSWORD", "front-n-test-pass")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    app = build_app(store=Store(tmp_path / "titan_e2e.db"))
    with TestClient(app) as client:
        headers = _auth_headers()
        _seed_store_candles(app.state.hub.store, "BTCUSDT.OTC", 45)

        # Check /api/state
        state_res = client.get("/api/state", headers=headers)
        assert state_res.status_code == 200
        state_body = state_res.json()
        assert "domain_authorization_matrix" in state_body
        assert "operational_guardrails" in state_body
        assert state_body["operational_guardrails"]["DECISION"] == DECISION_AGUARDAR
        rows = state_body["probabilities"]["rows"]
        assert len(rows) > 0
        for row in rows:
            for field in CANONICAL_CONTRACT_FIELDS:
                assert field in row, f"Missing {field} in /api/state probabilities row"
            assert row["market_domain"] == "XGLOBAL_OTC"
            assert row["contract_type"] == "OTC_BINARY_OPTION"
            assert row["cost_status"] == COST_DATA_BLOCKED
            assert row["market_validation_status"] == VALIDATION_DATA_BLOCKED
            assert row["decision"] == DECISION_AGUARDAR
            assert row["trace_id"]

        # Check /api/decisions (live runtime path)
        dec_res = client.get("/api/decisions", headers=headers)
        assert dec_res.status_code == 200
        dec_rows = dec_res.json()["decisions"]
        assert len(dec_rows) >= 1
        btc_dec = next(d for d in dec_rows if d["symbol"] == "BTCUSDT.OTC")
        for field in CANONICAL_CONTRACT_FIELDS:
            assert field in btc_dec, f"Missing {field} in /api/decisions"
        assert btc_dec["market_domain"] == "XGLOBAL_OTC"
        assert btc_dec["contract_type"] == "OTC_BINARY_OPTION"
        assert btc_dec["cost_status"] == COST_DATA_BLOCKED
        assert btc_dec["decision"] == DECISION_AGUARDAR
        assert btc_dec["signal"] == DECISION_AGUARDAR
        assert btc_dec["real_orders"] == 0

        # Check /api/candles
        c_res = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=headers)
        assert c_res.status_code == 200
        c_body = c_res.json()
        assert c_body["market_domain"] == "XGLOBAL_OTC"
        assert c_body["contract_type"] == "OTC_BINARY_OPTION"
        assert c_body["cost_status"] == COST_DATA_BLOCKED
        assert c_body["candles"][-1]["market_domain"] == "XGLOBAL_OTC"
        assert c_body["candles"][-1]["contract_type"] == "OTC_BINARY_OPTION"


def test_21_market_label_preserves_contract_identity() -> None:
    assert format_market_label("BTCUSDT", "CRYPTO_FUTURES") == "BTCUSDT — CRYPTO_FUTURES"
    assert format_market_label("BTCUSDT", "CRYPTO_SPOT") == "BTCUSDT — CRYPTO_SPOT"
    assert format_market_label("BTCUSD.OTC", "XGLOBAL_OTC") == "BTCUSD.OTC — XGLOBAL_OTC"
    assert ".OTC" in format_market_label("EURUSD.OTC", "XGLOBAL_OTC", "OTC_BINARY_OPTION")


def test_22_all_execution_pathways_remain_disabled_and_regression_intact() -> None:
    audit = audit_execution_pathways(repo_root=REPO_ROOT)
    g = audit["guardrails"]
    assert g["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert g["PAID_MANDATORY_DEPENDENCY"] is False
    assert g["REAL_ORDERS"] == 0
    assert g["LIVE_EXECUTION"] == "DISABLED"
    assert g["LIVE_COLLECTION_ENABLED"] is False
    assert g["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert g["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert g["SYNTHETIC_DATA"] == "PROHIBITED"
    assert g["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert g["DECISION"] == "AGUARDAR"

    # Confirm UI & backend closed all Front M gaps
    m_audit = audit_titan_codebase_contract(repo_root=REPO_ROOT)
    assert m_audit["ui_strips_otc_label"] is False
    assert m_audit["runtime_distinguishes_all_5_domains"] is True
    assert m_audit["ui_defaults_to_aguardar"] is True

    # Confirm Front M capability matrix consistency (no domain promoted)
    auth_matrix = get_domain_authorization_matrix()
    cap_matrix = build_capability_matrix()
    assert set(auth_matrix.keys()) == set(ALLOWED_MARKET_DOMAINS)
    for dom in ALLOWED_MARKET_DOMAINS:
        assert auth_matrix[dom]["directional_decision_authorized"] is False
        assert auth_matrix[dom]["real_orders_authorized"] is False
        assert auth_matrix[dom]["buy_sell_blocked"] is True
        assert cap_matrix["decisao_comprar_vender_aguardar"][dom]["status"] != "VALIDATED"

    # Confirm protected SHA-256 & holdout integrity
    sha = verify_protected_files_sha256(repo_root=REPO_ROOT)
    for rel in ("backend/app/http_auth.py", "render.yaml", "backend/requirements.txt"):
        assert sha["files"][rel]["match"] is True
    if Path(HOLDOUT_FREEZE_PATH).exists():
        h = verify_holdout_untouched(holdout_path=HOLDOUT_FREEZE_PATH)
        assert h["ok"] is True and h["violations"] == []
