"""Comprehensive tests for TITAN Android Companion Bridge (REST + WebSocket + Safety + Voice + Live Tick)."""

from __future__ import annotations

import base64
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.companion_bridge import (
    DECISION,
    MARTINGALE,
    MIN_STAKE_USD,
    TITAN_ASSET_CATALOG,
    calculate_stake,
    detect_market_closed,
    extract_countdown_seconds,
    extract_live_price,
    extract_visible_errors,
    normalize_asset_symbol,
    parse_balance_info,
    parse_voice_command,
    select_best_open_asset,
    select_open_assets,
)
from app.http_auth import reset_lockouts
from app.main import build_app
from app.store import Store


def _auth_header(password: str = "test-secret-pass") -> dict[str, str]:
    token = base64.b64encode(f"titan:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


@pytest.fixture
def companion_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    reset_lockouts()
    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    store = Store(tmp_path / "titan.db")
    app = build_app(store=store)
    with TestClient(app) as client:
        yield client
    store.close()
    reset_lockouts()


def test_unauthenticated_rejection_401(companion_client: TestClient) -> None:
    assert companion_client.get("/api/companion/status").status_code == 401
    assert companion_client.post("/api/companion/arm").status_code == 401
    assert companion_client.post("/api/companion/mode", json={"mode": "DEMO"}).status_code == 401
    assert companion_client.post("/api/companion/snapshot", json={"device_id": "d1"}).status_code == 401
    assert companion_client.post("/api/companion/ack", json={"command_id": "c1"}).status_code == 401


def test_default_mode_is_demo_and_safety_invariants(companion_client: TestClient) -> None:
    headers = _auth_header()
    data = companion_client.get("/api/companion/status", headers=headers).json()
    assert data["selected_mode"] == "DEMO"
    assert data["demo_only_default"] is True
    assert data["mode_match_required"] is True
    assert data["decision"] == DECISION == "AGUARDAR"
    assert data["martingale"] == MARTINGALE == "1.0x_HARD_BLOCKED"
    assert data["min_stake"] == MIN_STAKE_USD == 1.00
    assert len(data["asset_catalog"]) == 10


def test_mode_mismatch_blocks_real_and_unknown_on_demo(companion_client: TestClient) -> None:
    headers = _auth_header()
    companion_client.post("/api/companion/arm", headers=headers)
    buttons = {"buy": {"x": 100, "y": 500, "w": 200, "h": 80}}

    snap_real = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "p1", "account_mode": "REAL", "visible_texts": ["Conta Real", "$20.00"], "active_asset": "BTCUSDT.OTC", "balance_text": "$20.00", "detected_buttons": buttons, "requested_action": "TAP_BUY"},
    ).json()
    assert snap_real["action"] == "NOOP"
    assert snap_real["reason"] == "BLOCKED_ACCOUNT_MODE_MISMATCH"

    snap_unknown = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "p1", "visible_texts": ["Saldo", "$20.00"], "active_asset": "BTCUSDT.OTC", "balance_text": "$20.00", "detected_buttons": buttons, "requested_action": "TAP_BUY"},
    ).json()
    assert snap_unknown["action"] == "NOOP"
    assert snap_unknown["reason"] == "BLOCKED_ACCOUNT_MODE_MISMATCH"


def test_switching_to_real_requires_confirmation_and_matches_screen(companion_client: TestClient) -> None:
    headers = _auth_header()
    r_no = companion_client.post("/api/companion/mode", headers=headers, json={"mode": "REAL", "confirmed": False}).json()
    assert r_no["ok"] is False and r_no["reason"] == "REAL_MODE_CONFIRMATION_REQUIRED" and r_no["selected_mode"] == "DEMO"

    r_yes = companion_client.post("/api/companion/mode", headers=headers, json={"mode": "REAL", "confirmed": True}).json()
    assert r_yes["ok"] is True and r_yes["selected_mode"] == "REAL"

    companion_client.post("/api/companion/arm", headers=headers)
    buttons = {"buy": {"x": 100, "y": 500, "w": 200, "h": 80}}
    snap_demo = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "p2", "account_mode": "DEMO", "visible_texts": ["Conta Demo"], "active_asset": "BTCUSDT.OTC", "balance_text": "$100.00", "detected_buttons": buttons, "requested_action": "TAP_BUY"},
    ).json()
    assert snap_demo["reason"] == "BLOCKED_ACCOUNT_MODE_MISMATCH"

    snap_real = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "p2", "account_mode": "REAL", "visible_texts": ["Conta Real", "$20.00"], "active_asset": "BTCUSDT.OTC", "balance_text": "$20.00", "detected_buttons": buttons, "requested_action": "TAP_BUY"},
    ).json()
    assert snap_real["action"] == "TAP_BUY" and snap_real["mode_matched"] is True


def test_kill_switch_halts_immediately_in_both_modes(companion_client: TestClient) -> None:
    headers = _auth_header()
    buttons = {"buy": {"x": 10, "y": 20, "w": 100, "h": 40}}
    for mode in ("DEMO", "REAL"):
        companion_client.post("/api/companion/mode", headers=headers, json={"mode": mode, "confirmed": True})
        companion_client.post("/api/companion/arm", headers=headers, json={"reset_kill_switch": True})
        ks = companion_client.post("/api/companion/kill-switch", headers=headers).json()
        assert ks["kill_switch"] is True and ks["armed"] is False
        snap = companion_client.post(
            "/api/companion/snapshot", headers=headers,
            json={"device_id": "ks", "account_mode": mode, "active_asset": "BTCUSDT.OTC", "balance_text": "$20.00", "detected_buttons": buttons, "requested_action": "TAP_BUY"},
        ).json()
        assert snap["action"] == "NOOP" and snap["reason"] == "BLOCKED_KILL_SWITCH"


def test_screen_parsing_bankroll_and_closed_market_exclusion(companion_client: TestClient) -> None:
    assert parse_balance_info("$20.00") == (20.0, "USD")
    assert parse_balance_info("US$ 20") == (20.0, "USD")
    assert parse_balance_info("R$ 40,00") == (40.0, "BRL")
    assert normalize_asset_symbol("ETH") == "ETHUSDT.OTC"
    assert detect_market_closed(False, ["BTCUSDT.OTC", "Mercado fechado"]) is True

    headers = _auth_header()
    companion_client.post("/api/companion/arm", headers=headers)
    snap = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "c", "account_mode": "DEMO", "visible_texts": ["Conta Demo", "Mercado fechado"], "active_asset": "BTCUSDT.OTC", "balance_text": "$20.00", "market_closed": True, "detected_buttons": {"buy": {"x": 10, "y": 20, "w": 100, "h": 40}}, "requested_action": "TAP_BUY"},
    ).json()
    assert snap["action"] == "NOOP" and snap["reason"] == "BLOCKED_MARKET_CLOSED"


def test_auto_stake_sizing_and_explicit_override() -> None:
    assert calculate_stake(20.0)["stake"] == 1.00
    assert calculate_stake(100.0)["stake"] == 5.00
    assert calculate_stake(20.0, explicit_stake=20.0)["stake"] == 20.00
    assert calculate_stake(20.0, explicit_stake=50.0)["stake"] == 20.00
    assert calculate_stake(20.0, explicit_stake=0.50)["stake"] == 1.00
    assert calculate_stake(20.0, explicit_stake=-5.0)["ok"] is False


def test_voice_command_parsing_and_execution(companion_client: TestClient) -> None:
    assert parse_voice_command("Ultron, operar")["stake_mode"] == "AUTO"
    assert parse_voice_command("Ultron, operar com 20 dólares")["requested_stake"] == 20.0
    assert parse_voice_command("Ultron, operar com 50 centavos")["requested_stake"] == 0.50
    p4 = parse_voice_command("Ultron, operar em BTCUSDT.OTC com 5 dólares")
    assert p4["requested_asset"] == "BTCUSDT.OTC" and p4["requested_stake"] == 5.0
    assert parse_voice_command("Ultron, parar")["intent"] == "STOP"

    headers = _auth_header()
    v_op = companion_client.post("/api/companion/voice", headers=headers, json={"text": "Ultron, operar em ETH com 5 dólares"}).json()
    assert v_op["ok"] is True and v_op["target_asset"] == "ETHUSDT.OTC"
    v_stop = companion_client.post("/api/companion/voice", headers=headers, json={"text": "Ultron, parar"}).json()
    assert v_stop["kill_switch"] is True and v_stop["armed"] is False


def test_auto_asset_selection_excludes_closed_and_respects_override() -> None:
    candidates = [
        {"symbol": "BTCUSDT.OTC", "score": 0.95, "market_closed": True},
        {"symbol": "SOLUSDT.OTC", "score": 0.88, "market_closed": False},
        {"symbol": "ETHUSDT.OTC", "score": 0.80, "market_closed": False},
    ]
    assert select_best_open_asset(candidates)["selected_asset"] == "SOLUSDT.OTC"
    assert select_best_open_asset(candidates, preferred_asset="ETH")["selected_asset"] == "ETHUSDT.OTC"


def test_voice_multi_asset_count_parsing_and_selection() -> None:
    assert parse_voice_command("Ultron, operar em 4 ativos")["target_asset_count"] == 4
    assert parse_voice_command("Ultron, operar em 10 ativos")["target_asset_count"] == 10
    assert parse_voice_command("Ultron, operar em todos os ativos")["target_asset_count"] == "ALL"
    assert parse_voice_command("Ultron, operar")["target_asset_count"] is None

    cands = [{"symbol": sym, "score": 0.9 - i * 0.02, "market_closed": (i == 0)} for i, sym in enumerate(TITAN_ASSET_CATALOG)]
    assert len(select_open_assets(cands, target_asset_count=4)["selected_assets"]) == 4
    assert len(select_open_assets(cands, target_asset_count="ALL")["selected_assets"]) == 9


def test_countdown_visible_errors_and_dynamic_button_coordinates(companion_client: TestClient) -> None:
    assert extract_countdown_seconds(None, ["BTCUSDT.OTC", "0:15"]) == 15
    assert extract_countdown_seconds(None, ["Tempo 01:00"]) == 60
    assert "SALDO_INSUFICIENTE" in extract_visible_errors(None, ["Saldo insuficiente"])

    headers = _auth_header()
    companion_client.post("/api/companion/arm", headers=headers)

    err_snap = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "e1", "account_mode": "DEMO", "visible_texts": ["Conta Demo", "$20.00", "00:42", "Saldo insuficiente"], "active_asset": "BTCUSDT.OTC", "balance_text": "$20.00", "detected_buttons": {"buy": {"x": 100, "y": 500, "w": 200, "h": 80}}, "requested_action": "TAP_BUY"},
    ).json()
    assert err_snap["action"] == "NOOP" and err_snap["reason"] == "BLOCKED_VISIBLE_UI_ERROR" and err_snap["countdown_seconds"] == 42

    s1 = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "s1", "account_mode": "DEMO", "visible_texts": ["Conta Demo", "$20.00", "0:15"], "active_asset": "BTCUSDT.OTC", "balance_text": "$20.00", "detected_buttons": {"buy": {"x": 100, "y": 500, "w": 200, "h": 80}}, "requested_action": "TAP_BUY"},
    ).json()
    s2 = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "s1", "account_mode": "DEMO", "visible_texts": ["Conta Demo", "$20.00", "0:12"], "active_asset": "BTCUSDT.OTC", "balance_text": "$20.00", "detected_buttons": {"buy": {"x": 160, "y": 620, "w": 200, "h": 80}}, "requested_action": "TAP_BUY"},
    ).json()
    assert s1["tap"] == {"x": 200.0, "y": 540.0}
    assert s2["tap"] == {"x": 260.0, "y": 660.0}


def test_live_price_extraction_and_tick_delta_tracking(companion_client: TestClient) -> None:
    assert extract_live_price(None, None, ["Conta Demo", "$20.00", "1.08452"]) == (1.08452, "1.08452")
    assert extract_live_price(None, None, ["BTCUSDT.OTC", "94210.50"]) == (94210.5, "94210.50")

    headers = _auth_header()
    t1 = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "tick", "account_mode": "DEMO", "visible_texts": ["Conta Demo", "1.08452"], "active_asset": "EURUSD.OTC", "balance_text": "$20.00", "live_price_y": 312.5},
    ).json()
    assert t1["live_price"] == 1.08452 and t1["tick_delta"] is None

    t2 = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "tick", "account_mode": "DEMO", "visible_texts": ["Conta Demo", "1.08462"], "active_asset": "EURUSD.OTC", "balance_text": "$20.00", "live_price_y": 308.0},
    ).json()
    assert t2["live_price"] == 1.08462 and t2["tick_delta"] == 0.00010

    t3 = companion_client.post(
        "/api/companion/snapshot", headers=headers,
        json={"device_id": "tick", "account_mode": "DEMO", "visible_texts": ["Conta Demo", "1.08457"], "active_asset": "EURUSD.OTC", "balance_text": "$20.00", "live_price_y": 310.0},
    ).json()
    assert t3["live_price"] == 1.08457 and t3["tick_delta"] == -0.00005


def test_websocket_full_roundtrip_and_balance_reconciliation(companion_client: TestClient) -> None:
    headers = _auth_header()
    companion_client.post("/api/companion/arm", headers=headers)

    with companion_client.websocket_connect("/api/companion/ws?device_id=pixel-ws", headers=headers) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["selected_mode"] == "DEMO"

        now_ms = int(time.time() * 1000)
        ws.send_json({"type": "ping", "client_ts_ms": now_ms})
        assert ws.receive_json()["type"] == "pong"

        ws.send_json(
            {
                "type": "snapshot", "device_id": "pixel-ws", "account_mode": "DEMO",
                "visible_texts": ["Conta Demo", "$20.00", "BTCUSDT.OTC", "94210.50", "0:15"],
                "active_asset": "BTCUSDT.OTC", "balance_text": "$20.00",
                "detected_buttons": {"buy": {"x": 100, "y": 600, "w": 180, "h": 80}},
                "requested_action": "TAP_DEMO_BUY", "client_ts_ms": now_ms,
            }
        )
        cmd = ws.receive_json()
        assert cmd["type"] == "command" and cmd["action"] == "TAP_DEMO_BUY" and cmd["live_price"] == 94210.5
        cmd_id = cmd["command_id"]

        ws.send_json(
            {"type": "ack", "command_id": cmd_id, "device_id": "pixel-ws", "executed": True, "status": "EXECUTED", "execution_latency_ms": 14.5, "account_mode": "DEMO", "post_balance_text": "$19.00"}
        )
        ack = ws.receive_json()
        assert ack["type"] == "ack_recorded" and ack["balance_delta"] == -1.0


def test_dynamic_open_assets_beyond_seed_catalog_are_not_dropped() -> None:
    dynamic = [
        "BTCUSDT.OTC", "ETHUSDT.OTC", "SOLUSDT.OTC", "XRPUSDT.OTC", "ADAUSDT.OTC",
        "EURUSD.OTC", "GBPUSD.OTC", "EURGBP.OTC", "USDJPY.OTC", "GOOGLUSDT.OTC",
        "NZDUSD.OTC", "AUDCAD.OTC", "DOGEUSDT.OTC", "USDCHF.OTC", "NZDJPY.OTC", "LTCUSDT.OTC",
    ]
    assert len(dynamic) >= 15
    assert normalize_asset_symbol("NZDUSD.OTC") == "NZDUSD.OTC"
    assert normalize_asset_symbol("AUDCAD.OTC") == "AUDCAD.OTC"
    assert normalize_asset_symbol("DOGEUSDT.OTC") == "DOGEUSDT.OTC"
    assert normalize_asset_symbol("NZD/USD") == "NZDUSD.OTC"
    assert normalize_asset_symbol("ETH") == "ETHUSDT.OTC"

    candidates = [
        {"symbol": sym, "score": 0.99 - i * 0.01, "market_closed": False}
        for i, sym in enumerate(dynamic)
    ]
    selected_all = select_open_assets(candidates, target_asset_count="ALL")["selected_assets"]
    assert len(selected_all) == 16
    for sym in ("NZDUSD.OTC", "AUDCAD.OTC", "DOGEUSDT.OTC", "USDCHF.OTC", "NZDJPY.OTC", "LTCUSDT.OTC"):
        assert sym in selected_all

    selected_15 = select_open_assets(candidates, target_asset_count=15)["selected_assets"]
    assert len(selected_15) == 15
    assert parse_voice_command("Ultron, operar em 15 ativos")["target_asset_count"] == 15
