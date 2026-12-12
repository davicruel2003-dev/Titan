"""PAPER automático: só paper, stake fixa, sem inventar AGUARDAR."""

import base64
import os

from fastapi.testclient import TestClient

from app.auto_paper import UNCERTIFIED_LABEL, AutoPaper, choose_direction
from app.main import build_app
from app.safety import (
    EXTERNAL_FALLBACKS_DISABLED,
    KELLY,
    KellyLocked,
    LIVE_EXECUTION,
    MARTINGALE,
    PAPER_ONLY,
    REAL_ORDERS,
    SHADOW_ONLY,
    SYNTHETIC_DATA,
    kelly_fraction,
    safety_snapshot,
)
from app.store import Store

PASSWORD = "titan-test-secret"


def _book(tmp_path):
    store = Store(tmp_path / "auto.db")
    return store, AutoPaper(store)


def _open(auto, **overrides):
    payload = dict(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=100.0,
        now_ms=1_700_000_000_000,
        interval="1m",
        horizon=1,
        complete=True,
        has_live_probability=True,
    )
    payload.update(overrides)
    return auto.on_candle(**payload)


def test_direction_never_invents_a_side():
    assert choose_direction("AGUARDAR", False, "AGUARDAR")[0] == "AGUARDAR"
    assert choose_direction("HOLD", False, "HOLD")[0] == "AGUARDAR"
    assert choose_direction("COMPRA", False, "AGUARDAR")[0] == "AGUARDAR"
    side, label, certified, _source = choose_direction("AGUARDAR", False, "VENDA")
    assert side == "VENDA" and certified is False and label == UNCERTIFIED_LABEL
    side, label, certified, _source = choose_direction("COMPRA", True, "AGUARDAR")
    assert side == "COMPRA" and certified is True and label != UNCERTIFIED_LABEL


def test_off_does_not_trade_and_on_labels_uncertified(tmp_path):
    store, auto = _book(tmp_path)
    paper_before = store.account()["balance"]
    experimental_before = store.experimental_account()["balance"]
    closed = _open(auto)
    assert closed["opened"]["opened"] is False
    assert store.open_auto_trades() == []
    auto.set_enabled(True)
    opened = _open(auto)
    assert opened["opened"]["opened"] is True
    assert opened["opened"]["label"] == UNCERTIFIED_LABEL
    assert opened["opened"]["stake"] == 1.0
    trade = store.open_auto_trades()[0]
    assert trade["label"] == UNCERTIFIED_LABEL
    assert trade["stake"] == 1.0
    assert trade["payout_label"].endswith("NÃO AUTENTICADO")
    state = auto.state()
    assert state["status"] == "ON"
    assert state["open_trades"][0]["label"] == UNCERTIFIED_LABEL
    assert state["payout_autenticado"] == "NÃO AUTENTICADO"
    assert state["goal_1000_locked"] is True
    assert state["account"]["balance"] == 20.0
    assert state["real_orders"] == 0
    logs = store.recent_audit("auto_open")
    assert logs[0]["payload"]["label"] == UNCERTIFIED_LABEL
    assert logs[0]["payload"]["paper_only"] is True
    assert store.account()["balance"] == paper_before
    assert store.experimental_account()["balance"] == experimental_before


def test_aguardar_hold_and_stale_are_skipped(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    for suggestion in ("AGUARDAR", "HOLD", "ABSTÉM"):
        result = _open(auto, suggestion=suggestion, now_ms=1_700_000_000_000 + len(suggestion))
        assert result["opened"]["opened"] is False
    stale = _open(auto, fresh=False, now_ms=1_700_000_060_000)
    assert stale["opened"]["reason"] == "dados atrasados ou indisponíveis"
    missing = _open(auto, has_live_probability=False, suggestion="COMPRA", now_ms=1_700_000_120_000)
    assert missing["opened"]["opened"] is False
    assert store.auto_trades() == []
    skips = " ".join(row["payload"]["reason"] for row in store.recent_audit("auto_skip"))
    assert "AGUARDAR" in skips


def test_stake_stays_fixed_after_loss(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    _open(auto, suggestion="COMPRA", entry_close=100.0, now_ms=1_700_000_000_000)
    settled = auto.on_candle(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="AGUARDAR",
        fresh=True,
        source="LIVE_WS",
        entry_close=90.0,
        now_ms=1_700_000_060_000,
        has_live_probability=True,
    )
    assert settled["settled"][0]["result"] == "LOSS"
    assert settled["settled"][0]["pnl"] == -1.0
    assert settled["settled"][0]["payout_label"].endswith("NÃO AUTENTICADO")
    account = store.auto_account()
    assert account["stake"] == 1.0
    assert account["balance"] == 19.0
    _open(auto, suggestion="VENDA", entry_close=90.0, now_ms=1_700_000_120_000)
    second = store.open_auto_trades()[0]
    assert second["stake"] == 1.0
    assert second["label"] == UNCERTIFIED_LABEL
    won = auto.on_candle(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="AGUARDAR",
        fresh=True,
        source="LIVE_WS",
        entry_close=80.0,
        now_ms=1_700_000_180_000,
        has_live_probability=True,
    )
    assert won["settled"][0]["result"] == "WIN"
    assert won["settled"][0]["pnl"] == 0.8
    assert store.auto_account()["stake"] == 1.0
    assert store.auto_account()["balance"] == 19.8


def test_safety_flags_and_routes_stay_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    assert PAPER_ONLY == "ACTIVE"
    assert SHADOW_ONLY is True
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert EXTERNAL_FALLBACKS_DISABLED is True
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert KELLY == "LOCKED_PENDING_80PCT_CERTIFICATION"
    flags = safety_snapshot()
    assert flags["PAPER_ONLY"] == "ACTIVE"
    assert flags["SHADOW_ONLY"] is True
    assert flags["REAL_ORDERS"] == 0
    assert flags["LIVE_EXECUTION"] == "DISABLED"
    assert flags["payout_autenticado"] == "NÃO AUTENTICADO"
    try:
        kelly_fraction(0.6, 0.8)
        raise AssertionError("Kelly deveria continuar travado")
    except KellyLocked:
        pass
    app = build_app(Store(tmp_path / "api.db"))
    with TestClient(app) as client:
        assert client.get("/api/auto").status_code == 401
        assert client.post("/api/auto", json={"enabled": True}).status_code == 401
        token = base64.b64encode(f"titan:{os.environ['APP_PASSWORD']}".encode()).decode()
        headers = {"Authorization": f"Basic {token}"}
        denied = client.get("/api/safety")
        assert denied.status_code == 401
        turned = client.post("/api/auto", json={"enabled": True}, headers=headers)
        assert turned.status_code == 200
        assert turned.json()["status"] == "ON"
        assert turned.json()["stake"] == 1.0
        assert turned.json()["account"]["balance"] == 20.0
        assert turned.json()["goal_1000_locked"] is True
        body = client.get("/api/auto", headers=headers).json()
        assert body["status"] == "ON"
        safety = client.get("/api/safety", headers=headers).json()
        assert safety == flags
        page = client.get("/", headers=headers).text
        script = client.get("/static/app.js", headers=headers).text
        assert "Operar ${auto.status}" in script or "Operar " in script
        assert "TESTE — NÃO CERTIFICADO" in script
        assert "Depositar" not in page and "Sacar" not in page
        assert "Depositar" not in script and "Sacar" not in script
