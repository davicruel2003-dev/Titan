"""PAPER automático: só paper, stake fixa, sem inventar AGUARDAR."""

import base64
import os
import sqlite3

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
        integrity_ok=True,
    )
    payload.update(overrides)
    if "candle_open_time_ms" not in overrides:
        observed = int(payload["now_ms"])
        payload["candle_open_time_ms"] = (observed // 60_000) * 60_000 - 60_000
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


def test_invalid_integrity_flag_blocks_paper_entry(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened = _open(auto, suggestion="COMPRA", integrity_ok=False)
    assert opened["opened"]["opened"] is False
    assert opened["opened"]["reason"] == "dados atrasados ou indisponíveis"
    assert store.open_auto_trades() == []


def test_stake_stays_fixed_after_loss(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    _open(auto, suggestion="COMPRA", entry_close=100.0, now_ms=1_700_000_040_000)
    settled = auto.on_candle(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="AGUARDAR",
        fresh=True,
        source="LIVE_WS",
        entry_close=90.0,
        now_ms=1_700_000_100_000,
        has_live_probability=True,
        integrity_ok=True,
        candle_open_time_ms=1_700_000_040_000,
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
        integrity_ok=True,
        candle_open_time_ms=1_700_000_100_000,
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


def test_off_freezes_bankroll_and_pnl_completely(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    # Open and settle one WIN while ON -> balance 20.80
    first = _open(auto, symbol="BTCUSDT.OTC", suggestion="COMPRA", entry_close=100.0, now_ms=1_700_000_040_000)
    assert first["opened"]["opened"] is True
    win = auto.on_candle(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="AGUARDAR",
        fresh=True,
        source="LIVE_WS",
        entry_close=110.0,
        now_ms=1_700_000_100_000,
        has_live_probability=True,
        integrity_ok=True,
        candle_open_time_ms=1_700_000_040_000,
    )
    assert len(win["settled"]) == 1
    assert win["settled"][0]["result"] == "WIN"
    # Open two new trades that are still open when the user toggles OFF
    o1 = _open(auto, symbol="EURUSD.OTC", suggestion="COMPRA", entry_close=1.1000, now_ms=1_700_000_100_000)
    o2 = _open(auto, symbol="ADAUSDT.OTC", suggestion="VENDA", entry_close=0.5000, now_ms=1_700_000_100_000)
    assert o1["opened"]["opened"] is True and o2["opened"]["opened"] is True
    assert len(store.open_auto_trades()) == 2

    snap_before = dict(store.auto_account())
    assert snap_before["balance"] == 20.8
    assert snap_before["wins"] == 1
    assert snap_before["losses"] == 0
    assert snap_before["ties"] == 0

    # Turn OFF: pending open paper trades are canceled without touching balance or +/- P&L
    off_state = auto.set_enabled(False)
    assert off_state["enabled"] is False
    assert off_state["status"] == "OFF"
    assert off_state["open_trades"] == []
    assert off_state["active_assets_count"] == 0
    assert off_state["account"] == snap_before

    # Subsequent candles (both favorable and adverse moves) must NEVER move balance or P&L
    for i, (sym, price) in enumerate([
        ("EURUSD.OTC", 0.9000),
        ("EURUSD.OTC", 1.5000),
        ("ADAUSDT.OTC", 0.9000),
        ("BTCUSDT.OTC", 50.0),
    ]):
        res = auto.on_candle(
            symbol=sym,
            certified_signal="COMPRA",
            certified=True,
            suggestion="COMPRA",
            fresh=True,
            source="LIVE_WS",
            entry_close=price,
            now_ms=1_700_000_180_000 + i * 60_000,
            has_live_probability=True,
            integrity_ok=True,
        )
        assert res["settled"] == []
        assert res["opened"]["opened"] is False
        assert store.auto_account() == snap_before

    # Defense-in-depth: even if an unsettled row existed while OFF, _settle_due and on_candle refuse to settle it
    store.add_auto_trade(
        {
            "symbol": "BTCUSDT.OTC",
            "direction": "COMPRA",
            "stake": 1.0,
            "label": UNCERTIFIED_LABEL,
            "certified": False,
            "payout_source": "SUPOSTO_NAO_AUTENTICADO",
            "payout_rate": 0.8,
            "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
            "opened_at_ms": 1_700_000_040_000,
            "horizon": 1,
            "entry_close": 100.0,
            "interval": "1m",
            "signal_source": "suggestion",
        }
    )
    assert auto._settle_due("BTCUSDT.OTC", 50.0, 1_700_000_900_000, "1m") == []
    res_still_off = _open(auto, symbol="BTCUSDT.OTC", entry_close=150.0, now_ms=1_700_000_960_000)
    assert res_still_off["settled"] == []
    assert res_still_off["opened"]["opened"] is False
    assert store.auto_account() == snap_before


def test_auto_settlement_requires_exact_candle_and_is_idempotent(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000
    opened = _open(auto, suggestion="COMPRA", entry_close=100.0, now_ms=opened_at)
    trade_id = opened["opened"]["trade_id"]

    # Candle anterior ao vencimento e candle posterior não podem liquidar a operação.
    assert auto._settle_due("BTCUSDT.OTC", 110.0, opened_at + 60_000, "1m",
                            candle_open_time_ms=opened_at - 60_000, integrity_ok=True) == []
    assert auto._settle_due("BTCUSDT.OTC", 110.0, opened_at + 120_000, "1m",
                            candle_open_time_ms=opened_at + 60_000, integrity_ok=True) == []
    assert store.auto_account()["balance"] == 20.0

    settled = auto._settle_due("BTCUSDT.OTC", 110.0, opened_at + 60_000, "1m",
                               candle_open_time_ms=opened_at, integrity_ok=True)
    assert len(settled) == 1
    assert settled[0]["trade_id"] == trade_id
    assert settled[0]["result"] == "WIN"
    assert store.auto_account()["balance"] == 20.8

    # Repetir o mesmo evento não duplica saldo, contadores ou auditoria.
    assert auto._settle_due("BTCUSDT.OTC", 110.0, opened_at + 60_000, "1m",
                            candle_open_time_ms=opened_at, integrity_ok=True) == []
    assert store.auto_account()["balance"] == 20.8
    assert store.auto_account()["wins"] == 1
    assert len(store.recent_audit("auto_settle")) == 1



def test_auto_settlement_normalizes_live_websocket_source(tmp_path):
    for index, source in enumerate(("live_ws", " LIVE_WS ")):
        store, auto = _book(tmp_path / str(index))
        auto.set_enabled(True)
        opened_at = 1_700_000_040_000
        opened = _open(auto, suggestion="COMPRA", now_ms=opened_at)
        assert opened["opened"]["opened"] is True

        settled = auto._settle_due(
            "BTCUSDT.OTC",
            110.0,
            opened_at + 60_000,
            "1m",
            candle_open_time_ms=opened_at,
            candle_source=source,
            integrity_ok=True,
        )
        assert len(settled) == 1
        assert settled[0]["result"] == "WIN"
        store.close()


def test_auto_settlement_still_rejects_non_live_candle_source(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000
    opened = _open(auto, suggestion="COMPRA", now_ms=opened_at)
    assert opened["opened"]["opened"] is True

    settled = auto._settle_due(
        "BTCUSDT.OTC",
        110.0,
        opened_at + 60_000,
        "1m",
        candle_open_time_ms=opened_at,
        candle_source="BACKFILL",
        integrity_ok=True,
    )
    assert settled == []
    assert len(store.open_auto_trades()) == 1
    assert store.auto_account()["balance"] == 20.0
    store.close()

def test_cancelled_auto_trades_are_retained_but_not_learned(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened = _open(auto, suggestion="COMPRA", now_ms=1_700_000_040_000)
    trade_id = opened["opened"]["trade_id"]

    auto.set_enabled(False)

    rows = store.auto_trades(100)
    canceled = next(row for row in rows if row["id"] == trade_id)
    assert canceled["status"] == "CANCELED"
    assert canceled["result"] == "CANCELED"
    assert canceled["pnl"] == 0.0
    assert store.open_auto_trades() == []
    assert all(row["id"] != trade_id for row in store.settled_auto_trades())
    assert store.auto_account()["balance"] == 20.0


def test_invalid_live_price_and_non_live_source_are_rejected(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    invalid = _open(auto, entry_close=float("nan"), now_ms=1_700_000_040_000)
    assert invalid["opened"]["opened"] is False
    rest = _open(auto, source="REST_HISTORICAL", entry_close=100.0, now_ms=1_700_000_040_000)
    assert rest["opened"]["opened"] is False
    assert store.open_auto_trades() == []


def test_auto_settlement_defaults_to_fail_closed_integrity(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000
    opened = _open(auto, suggestion="COMPRA", entry_close=100.0, now_ms=opened_at)
    assert opened["opened"]["opened"] is True
    # Omitting the integrity flag must never authorize a settlement.
    assert auto._settle_due(
        "BTCUSDT.OTC", 110.0, opened_at + 60_000, "1m",
        candle_open_time_ms=opened_at,
    ) == []
    assert store.open_auto_trades()
    assert store.auto_account()["balance"] == 20.0


def test_atomic_store_refuses_settlement_after_auto_is_off(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened = _open(auto, suggestion="COMPRA", now_ms=1_700_000_040_000)
    trade_id = opened["opened"]["trade_id"]
    auto.set_enabled(False)

    # Defense-in-depth: direct store calls cannot settle after OFF.
    result = store.settle_auto_trade_atomic(
        trade_id,
        exit_close=110.0,
        closed_at_ms=1_700_000_100_000,
        fixed_stake=1.0,
        payout_rate=0.8,
        audit_payload={"symbol": "BTCUSDT.OTC"},
    )
    assert result is None
    row = next(t for t in store.auto_trades(100) if t["id"] == trade_id)
    assert row["status"] == "CANCELED"
    assert store.auto_account()["balance"] == 20.0
    assert len(store.recent_audit("auto_settle")) == 0
    assert len(store.recent_audit("auto_cancel_on_off")) == 1


def test_store_refuses_auto_trade_insert_when_off(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(False)
    trade_id = store.add_auto_trade({
        "symbol": "BTCUSDT.OTC",
        "direction": "COMPRA",
        "stake": 1.0,
        "label": UNCERTIFIED_LABEL,
        "certified": False,
        "payout_source": "SUPOSTO_NAO_AUTENTICADO",
        "payout_rate": 0.8,
        "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
        "opened_at_ms": 1_700_000_040_000,
        "horizon": 1,
        "entry_close": 100.0,
        "interval": "1m",
        "signal_source": "suggestion",
    })
    assert trade_id is None
    assert store.open_auto_trades() == []
    assert store.auto_account()["balance"] == 20.0


def test_auto_trade_insert_enforces_symbol_and_portfolio_limits_atomically(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)

    def payload(symbol):
        return {
            "symbol": symbol,
            "direction": "COMPRA",
            "stake": 1.0,
            "label": UNCERTIFIED_LABEL,
            "certified": False,
            "payout_source": "SUPOSTO_NAO_AUTENTICADO",
            "payout_rate": 0.8,
            "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
            "opened_at_ms": 1_700_000_040_000,
            "horizon": 1,
            "entry_close": 100.0,
            "interval": "1m",
            "signal_source": "suggestion",
        }

    first = store.add_auto_trade(payload("BTCUSDT.OTC"), max_assets_allowed=1)
    duplicate = store.add_auto_trade(payload("BTCUSDT.OTC"), max_assets_allowed=1)
    different_asset_over_cap = store.add_auto_trade(payload("ETHUSDT.OTC"), max_assets_allowed=1)

    assert first is not None
    assert duplicate is None
    assert different_asset_over_cap is None
    assert len(store.open_auto_trades()) == 1
    assert store.open_auto_trades()[0]["symbol"] == "BTCUSDT.OTC"
    assert store.auto_account()["stake"] == 1.0
    assert store.auto_account()["balance"] == 20.0


def test_auto_trade_rechecks_bankroll_cap_inside_transaction(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    trade = {
        "symbol": "BTCUSDT.OTC",
        "direction": "COMPRA",
        "stake": 1.0,
        "label": UNCERTIFIED_LABEL,
        "certified": False,
        "payout_source": "SUPOSTO_NAO_AUTENTICADO",
        "payout_rate": 0.8,
        "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
        "opened_at_ms": 1_700_000_040_000,
        "horizon": 1,
        "entry_close": 100.0,
        "interval": "1m",
        "signal_source": "suggestion",
    }
    first = store.add_auto_trade(trade, max_assets_allowed=10)
    assert first is not None

    account = store.auto_account()
    account["balance"] = 4.99
    store.save_auto_account(account)

    second = dict(trade, symbol="ETHUSDT.OTC", opened_at_ms=1_700_000_100_000)
    rejected = store.add_auto_trade(second, max_assets_allowed=10)

    assert rejected is None
    assert len(store.open_auto_trades()) == 1
    assert store.auto_account()["balance"] == 4.99


def test_auto_trade_uses_transactional_portfolio_mode_not_stale_caller_cap(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    store.set_auto_portfolio_mode("SNIPER")
    base = {
        "direction": "COMPRA",
        "stake": 1.0,
        "label": UNCERTIFIED_LABEL,
        "certified": False,
        "payout_source": "SUPOSTO_NAO_AUTENTICADO",
        "payout_rate": 0.8,
        "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
        "opened_at_ms": 1_700_000_040_000,
        "horizon": 1,
        "entry_close": 100.0,
        "interval": "5m",
        "signal_source": "suggestion",
    }
    first = store.add_auto_trade(dict(base, symbol="BTCUSDT.OTC"), max_assets_allowed=10)
    second = store.add_auto_trade(
        dict(base, symbol="ETHUSDT.OTC", opened_at_ms=1_700_000_100_000),
        max_assets_allowed=10,
    )
    assert first is not None
    assert second is None
    assert len(store.open_auto_trades()) == 1


def test_concurrent_auto_entries_cannot_exceed_portfolio_cap(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    db_path = tmp_path / "concurrent-auto.db"
    store_a = Store(db_path)
    store_b = Store(db_path)
    AutoPaper(store_a).set_enabled(True)
    payloads = []
    for symbol in ("BTCUSDT.OTC", "ETHUSDT.OTC"):
        payloads.append({
            "symbol": symbol,
            "direction": "COMPRA",
            "stake": 1.0,
            "label": UNCERTIFIED_LABEL,
            "certified": False,
            "payout_source": "SUPOSTO_NAO_AUTENTICADO",
            "payout_rate": 0.8,
            "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
            "opened_at_ms": 1_700_000_040_000,
            "horizon": 1,
            "entry_close": 100.0,
            "interval": "1m",
            "signal_source": "suggestion",
        })

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(store_a.add_auto_trade, payloads[0], max_assets_allowed=1),
            pool.submit(store_b.add_auto_trade, payloads[1], max_assets_allowed=1),
        ]
        results = [future.result(timeout=10) for future in futures]

    assert sum(result is not None for result in results) == 1
    assert len(store_a.open_auto_trades()) == 1
    store_a.close()
    store_b.close()


def test_concurrent_settlement_across_connections_is_idempotent(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    store_a, auto = _book(tmp_path)
    # Reopen a second independent SQLite connection to the same database.
    store_b = Store(store_a.path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000
    opened = _open(auto, suggestion="COMPRA", entry_close=100.0, now_ms=opened_at)
    trade_id = opened["opened"]["trade_id"]

    def settle(store):
        return store.settle_auto_trade_atomic(
            trade_id,
            exit_close=110.0,
            closed_at_ms=opened_at + 60_000,
            fixed_stake=1.0,
            payout_rate=0.8,
            audit_payload={"symbol": "BTCUSDT.OTC"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(settle, (store_a, store_b)))

    assert sum(result is not None for result in results) == 1
    account = store_a.auto_account()
    assert account["balance"] == 20.8
    assert account["wins"] == 1
    assert account["losses"] == 0
    assert len(store_a.recent_audit("auto_settle")) == 1
    settled = next(row for row in store_a.auto_trades(100) if row["id"] == trade_id)
    assert settled["status"] == "SETTLED"
    assert settled["result"] == "WIN"
    store_a.close()
    store_b.close()


def test_session_reset_cancels_open_auto_trade_and_persists_off(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened = _open(auto, suggestion="COMPRA", entry_close=100.0, now_ms=1_700_000_040_000)
    assert opened["opened"]["opened"] is True
    trade_id = opened["opened"]["trade_id"]

    reset = store.reset_simulation()

    assert reset["archived_session_id"] is not None
    assert store.auto_enabled() is False
    assert store.open_auto_trades() == []
    trade = next(row for row in store.auto_trades(100) if row["id"] == trade_id)
    assert trade["status"] == "CANCELED"
    assert trade["result"] == "CANCELED"
    assert store.auto_account()["balance"] == 20.0
    assert store._operar_flag().read_text(encoding="utf-8") == "0"
    assert len(store.recent_audit("auto_cancel_on_session_reset")) == 1


def test_auto_settlement_rejects_malformed_observation_timestamp(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000
    opened = _open(auto, suggestion="COMPRA", now_ms=opened_at)
    assert opened["opened"]["opened"] is True

    # Timestamp de observação inválido não pode derrubar o scanner nem liquidar.
    assert auto._settle_due(
        "BTCUSDT.OTC",
        110.0,
        "timestamp-invalido",
        "1m",
        candle_open_time_ms=opened_at,
        integrity_ok=True,
    ) == []
    assert store.open_auto_trades()
    assert store.auto_account()["balance"] == 20.0


def test_auto_settlement_requires_integer_aligned_nonnegative_timestamps(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000
    opened = _open(auto, suggestion="COMPRA", now_ms=opened_at)
    assert opened["opened"]["opened"] is True

    invalid_events = [
        (float(opened_at), opened_at + 60_000),
        (opened_at + 1, opened_at + 60_000),
        (opened_at, float(opened_at + 60_000)),
        (opened_at, -1),
        (-60_000, opened_at + 60_000),
    ]
    for candle_open, observed_at in invalid_events:
        assert auto._settle_due(
            "BTCUSDT.OTC",
            110.0,
            observed_at,
            "1m",
            candle_open_time_ms=candle_open,
            integrity_ok=True,
        ) == []
        assert store.auto_account()["balance"] == 20.0
        assert store.open_auto_trades()



def test_auto_settlement_rejects_non_m1_aligned_persisted_entry_time(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    with store._lock:
        cur = store._conn.execute(
            """INSERT INTO auto_trades(
                symbol, direction, stake, label, certified, payout_source, payout_rate,
                payout_label, opened_at_ms, horizon, entry_close, interval, signal_source
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "BTCUSDT.OTC", "COMPRA", 1.0, UNCERTIFIED_LABEL, 0,
                "SUPOSTO_NAO_AUTENTICADO", 0.8, "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
                1_700_000_000_001, 1, 100.0, "1m", "suggestion",
            ),
        )
        store._conn.commit()
        trade_id = int(cur.lastrowid)
    assert trade_id is not None
    assert auto._settle_due(
        "BTCUSDT.OTC", 110.0, 1_700_000_040_000, "1m",
        candle_open_time_ms=1_699_999_980_000, integrity_ok=True,
    ) == []
    assert store.auto_account()["balance"] == 20.0
    assert len(store.open_auto_trades()) == 1


def test_auto_settlement_allows_m5_entry_at_real_m1_close_not_m5_boundary(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000  # M1-aligned, intentionally not M5-aligned
    trade_id = store.add_auto_trade({
        "symbol": "BTCUSDT.OTC",
        "direction": "COMPRA",
        "stake": 1.0,
        "label": UNCERTIFIED_LABEL,
        "certified": False,
        "payout_source": "SUPOSTO_NAO_AUTENTICADO",
        "payout_rate": 0.8,
        "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
        "opened_at_ms": opened_at,
        "horizon": 1,
        "entry_close": 100.0,
        "interval": "5m",
        "signal_source": "suggestion",
    })
    assert trade_id is not None
    due_at = opened_at + 300_000
    settled = auto._settle_due(
        "BTCUSDT.OTC", 101.0, due_at + 2_000, "1m",
        candle_open_time_ms=due_at - 60_000, integrity_ok=True,
    )
    assert len(settled) == 1
    assert settled[0]["result"] == "WIN"



def test_auto_entry_rejects_invalid_explicit_entry_candle_timestamp(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened = auto._maybe_open(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=100.0,
        now_ms=1_700_000_040_000,
        entry_time_ms=1_700_000_040_001,
        interval="1m",
        horizon=1,
        complete=True,
        has_live_probability=True,
        integrity_ok=True,
    )
    assert opened["opened"] is False
    assert store.open_auto_trades() == []


def test_auto_settlement_allows_m15_entry_at_real_m1_close_not_m15_boundary(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000  # M1-aligned, intentionally not M15-aligned
    trade_id = store.add_auto_trade({
        "symbol": "BTCUSDT.OTC",
        "direction": "COMPRA",
        "stake": 1.0,
        "label": UNCERTIFIED_LABEL,
        "certified": False,
        "payout_source": "SUPOSTO_NAO_AUTENTICADO",
        "payout_rate": 0.8,
        "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
        "opened_at_ms": opened_at,
        "horizon": 1,
        "entry_close": 100.0,
        "interval": "15m",
        "signal_source": "suggestion",
    })
    assert trade_id is not None
    due_at = opened_at + 900_000
    settled = auto._settle_due(
        "BTCUSDT.OTC", 101.0, due_at + 2_000, "1m",
        candle_open_time_ms=due_at - 60_000, integrity_ok=True,
    )
    assert len(settled) == 1
    assert settled[0]["result"] == "WIN"


def test_auto_open_audit_failure_rolls_back_trade_atomically(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    with store._lock:
        store._conn.execute(
            """CREATE TRIGGER reject_auto_open_audit
               BEFORE INSERT ON audit
               WHEN NEW.kind='auto_open'
               BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END"""
        )
        store._conn.commit()

    try:
        _open(auto, suggestion="COMPRA")
        raise AssertionError("A falha de auditoria deveria abortar a abertura PAPER")
    except sqlite3.IntegrityError as exc:
        assert "audit unavailable" in str(exc)

    assert store.open_auto_trades() == []
    assert store.auto_trades() == []
    assert store.auto_account()["balance"] == 20.0
    assert store.auto_account()["stake"] == 1.0


def test_auto_open_audit_contains_persisted_trade_id(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    result = _open(auto, suggestion="COMPRA")
    trade_id = result["opened"]["trade_id"]
    audit = store.recent_audit("auto_open", limit=1)[0]
    assert audit["payload"]["trade_id"] == trade_id
    assert store.open_auto_trades()[0]["id"] == trade_id


def test_auto_mode_change_and_audit_roll_back_together(tmp_path):
    store, auto = _book(tmp_path)
    with store._lock:
        store._conn.execute(
            """CREATE TRIGGER reject_auto_mode_audit
               BEFORE INSERT ON audit
               WHEN NEW.kind='auto_mode'
               BEGIN SELECT RAISE(ABORT, 'mode audit unavailable'); END"""
        )
        store._conn.commit()

    try:
        auto.set_enabled(True)
        raise AssertionError("A falha de auditoria deveria abortar a alteração de modo")
    except sqlite3.IntegrityError as exc:
        assert "mode audit unavailable" in str(exc)

    assert store.auto_enabled() is False
    assert store.recent_audit("auto_mode", limit=5) == []


def test_auto_disable_audit_failure_preserves_mode_and_open_trades(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened = _open(auto, suggestion="COMPRA")
    assert opened["opened"]["opened"] is True
    with store._lock:
        store._conn.execute(
            """CREATE TRIGGER reject_auto_mode_audit
               BEFORE INSERT ON audit
               WHEN NEW.kind='auto_mode'
               BEGIN SELECT RAISE(ABORT, 'mode audit unavailable'); END"""
        )
        store._conn.commit()

    try:
        auto.set_enabled(False)
        raise AssertionError("A falha de auditoria deveria reverter o desligamento")
    except sqlite3.IntegrityError as exc:
        assert "mode audit unavailable" in str(exc)

    assert store.auto_enabled() is True
    assert len(store.open_auto_trades()) == 1
    assert store.recent_audit("auto_cancel_on_off", limit=5) == []


def test_portfolio_mode_change_and_audit_roll_back_together(tmp_path):
    store, auto = _book(tmp_path)
    with store._lock:
        store._conn.execute(
            """CREATE TRIGGER reject_portfolio_audit
               BEFORE INSERT ON audit
               WHEN NEW.kind='auto_portfolio_mode'
               BEGIN SELECT RAISE(ABORT, 'portfolio audit unavailable'); END"""
        )
        store._conn.commit()

    try:
        auto.set_portfolio_mode("SNIPER")
        raise AssertionError("A falha de auditoria deveria reverter o modo de carteira")
    except sqlite3.IntegrityError as exc:
        assert "portfolio audit unavailable" in str(exc)

    assert store.auto_portfolio_mode() == "10_ATIVOS"
    assert store.recent_audit("auto_portfolio_mode", limit=5) == []


def test_auto_veto_survives_skip_audit_storage_failure(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    with store._lock:
        store._conn.execute(
            """CREATE TRIGGER reject_auto_skip_audit
               BEFORE INSERT ON audit
               WHEN NEW.kind='auto_skip'
               BEGIN SELECT RAISE(ABORT, 'skip audit unavailable'); END"""
        )
        store._conn.commit()

    result = auto._maybe_open(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=100.0,
        now_ms=1_700_000_040_000,
        entry_time_ms=1_700_000_040_000,
        interval="1m",
        horizon=1,
        complete=True,
        has_live_probability=True,
        market_closed=True,
        integrity_ok=True,
    )

    assert result["opened"] is False
    assert result["market_closed"] is True
    assert "mercado fechado" in result["reason"]
    assert store.open_auto_trades() == []


def test_session_reset_rolls_back_all_state_when_audit_fails(tmp_path):
    for rejected_kind in ("auto_cancel_on_session_reset", "paper_session"):
        case_dir = tmp_path / rejected_kind
        case_dir.mkdir()
        store, auto = _book(case_dir)
        auto.set_enabled(True)
        opened = _open(auto, suggestion="COMPRA", entry_close=100.0)
        assert opened["opened"]["opened"] is True
        initial_session = store.current_session_id()
        initial_auto = store.auto_account()
        initial_paper = store.account()
        with store._lock:
            store._conn.execute(
                f"""CREATE TRIGGER reject_session_reset_audit
                    BEFORE INSERT ON audit
                    WHEN NEW.kind='{rejected_kind}'
                    BEGIN SELECT RAISE(ABORT, 'session audit unavailable'); END"""
            )
            store._conn.commit()

        try:
            store.reset_simulation()
            raise AssertionError("A falha de auditoria deveria reverter a troca de sessão")
        except sqlite3.IntegrityError as exc:
            assert "session audit unavailable" in str(exc)

        assert store.current_session_id() == initial_session
        assert store.auto_enabled() is True
        assert len(store.open_auto_trades()) == 1
        assert store.auto_account()["balance"] == initial_auto["balance"]
        assert store.account()["balance"] == initial_paper["balance"]
        assert store.recent_audit("auto_cancel_on_session_reset", limit=5) == []
        assert store.recent_audit("paper_session", limit=5) == []
        store.close()


def test_auto_mode_commit_survives_legacy_flag_write_failure(tmp_path, monkeypatch):
    store, auto = _book(tmp_path)

    class UnwritableFlag:
        def write_text(self, *args, **kwargs):
            raise OSError("filesystem unavailable")

    monkeypatch.setattr(store, "_operar_flag", lambda: UnwritableFlag())

    state = auto.set_enabled(True)

    assert state["enabled"] is True
    assert store.auto_enabled() is True
    assert store.recent_audit("auto_mode", limit=1)[0]["payload"]["enabled"] is True


def test_auto_settlement_rejects_nonfinite_or_invalid_values_without_mutation(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000
    opened = _open(auto, suggestion="COMPRA", entry_close=100.0, now_ms=opened_at)
    trade_id = opened["opened"]["trade_id"]
    base = {
        "trade_id": trade_id,
        "closed_at_ms": opened_at + 60_000,
        "fixed_stake": 1.0,
        "payout_rate": 0.8,
        "audit_payload": {"symbol": "BTCUSDT.OTC"},
    }
    invalid_calls = [
        {"exit_close": float("nan")},
        {"exit_close": float("inf")},
        {"exit_close": 0.0},
        {"payout_rate": float("nan")},
        {"payout_rate": float("inf")},
        {"payout_rate": 1.01},
        {"fixed_stake": float("inf")},
        {"closed_at_ms": float(opened_at + 60_000)},
        {"closed_at_ms": -1},
        {"trade_id": True},
        {"audit_payload": {"metric": float("nan")}},
    ]
    for invalid in invalid_calls:
        args = dict(base, exit_close=110.0)
        args.update(invalid)
        try:
            store.settle_auto_trade_atomic(**args)
            raise AssertionError(f"Liquidação deveria rejeitar valores inválidos: {invalid}")
        except ValueError:
            pass
        assert len(store.open_auto_trades()) == 1
        assert store.auto_account()["balance"] == 20.0
        assert store.recent_audit("auto_settle", limit=5) == []

    store.close()


def test_store_rejects_invalid_open_trade_payloads_before_mutation(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    valid = {
        "symbol": "BTCUSDT.OTC",
        "direction": "COMPRA",
        "stake": 1.0,
        "label": UNCERTIFIED_LABEL,
        "certified": False,
        "payout_source": "SUPOSTO_NAO_AUTENTICADO",
        "payout_rate": 0.8,
        "payout_label": "NÃO AUTENTICADO",
        "opened_at_ms": 1_700_000_000_000,
        "horizon": 1,
        "entry_close": 100.0,
        "interval": "1m",
        "signal_source": "LIVE_WS",
    }
    invalid_cases = [
        {"symbol": "UNSUPPORTED.PAIR"},
        {"direction": "AGUARDAR"},
        {"direction": "BUY"},
        {"interval": "2m"},
        {"opened_at_ms": True},
        {"opened_at_ms": -1},
        {"opened_at_ms": 1.5},
        {"opened_at_ms": 1_700_000_000_001},
        {"horizon": True},
        {"horizon": 0},
        {"horizon": 1.5},
        {"entry_close": float("nan")},
        {"entry_close": float("inf")},
        {"entry_close": 0},
        {"payout_rate": float("nan")},
        {"payout_rate": float("inf")},
        {"payout_rate": 1.01},
        {"stake": float("inf")},
    ]
    for changes in invalid_cases:
        payload = {**valid, **changes}
        try:
            store.add_auto_trade(payload)
        except ValueError:
            pass
        else:
            raise AssertionError(f"payload inválido aceito: {changes}")
        assert store.open_auto_trades() == []
        assert store.auto_account()["balance"] == 20.0

    try:
        store.add_auto_trade(valid, audit_payload={"metric": float("nan")})
    except ValueError:
        pass
    else:
        raise AssertionError("auditoria PAPER com NaN foi aceita")
    assert store.open_auto_trades() == []
    assert store.auto_account()["balance"] == 20.0
    store.close()


def test_store_rejects_paper_settlement_outside_exact_expiry(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    opened_at = 1_700_000_040_000
    opened = _open(auto, suggestion="COMPRA", entry_close=100.0, now_ms=opened_at)
    trade_id = opened["opened"]["trade_id"]
    try:
        store.settle_auto_trade_atomic(
            trade_id,
            exit_close=110.0,
            closed_at_ms=opened_at + 120_000,
            fixed_stake=1.0,
            payout_rate=0.8,
            audit_payload={"symbol": "BTCUSDT.OTC"},
        )
    except RuntimeError as exc:
        assert "vencimento exato" in str(exc)
    else:
        raise AssertionError("liquidação fora do vencimento foi aceita")
    assert len(store.open_auto_trades()) == 1
    assert store.auto_account()["balance"] == 20.0
    assert store.recent_audit("auto_settle") == []
    settled = store.settle_auto_trade_atomic(
        trade_id,
        exit_close=110.0,
        closed_at_ms=opened_at + 60_000,
        fixed_stake=1.0,
        payout_rate=0.8,
        audit_payload={"symbol": "BTCUSDT.OTC"},
    )
    assert settled["result"] == "WIN"
    assert store.auto_account()["balance"] == 20.8
    store.close()


def test_mode_and_generic_audit_reject_nonfinite_json_without_state_change(tmp_path):
    store, auto = _book(tmp_path)
    try:
        store.set_auto_enabled_and_cancel(
            True,
            audit_payload={"metric": float("nan")},
        )
    except ValueError:
        pass
    else:
        raise AssertionError("auto_mode aceitou auditoria com NaN")
    assert store.auto_enabled() is False
    assert store.recent_audit("auto_mode", limit=5) == []

    try:
        store.set_auto_portfolio_mode(
            "SNIPER",
            audit_payload={"metric": float("-inf")},
        )
    except ValueError:
        pass
    else:
        raise AssertionError("auto_portfolio_mode aceitou auditoria com -Infinity")
    assert store.auto_portfolio_mode() == "10_ATIVOS"
    assert store.recent_audit("auto_portfolio_mode", limit=5) == []

    try:
        store.audit("diagnostic_metric", {"value": float("inf")})
    except ValueError:
        pass
    else:
        raise AssertionError("auditoria genérica aceitou Infinity")
    assert store.recent_audit("diagnostic_metric", limit=5) == []
    store.close()


def test_auto_entry_fails_closed_without_candle_timestamp(tmp_path):
    store, auto = _book(tmp_path)
    auto.set_enabled(True)
    result = _open(auto, suggestion="COMPRA", candle_open_time_ms=None)
    assert result["opened"]["opened"] is False
    assert result["opened"]["reason"] == "dados atrasados ou indisponíveis"
    assert store.open_auto_trades() == []
    assert store.recent_audit("auto_open", limit=5) == []
    store.close()



def test_auto_settlement_enforces_feed_lag_boundaries(tmp_path):
    # O fechamento do candle é opened_at + 60s. O recebimento pode ocorrer
    # no máximo 5s antes e 120s depois; fora dessa janela, não liquida.
    cases = (
        (-5_001, False),
        (-5_000, True),
        (120_000, True),
        (120_001, False),
    )
    for index, (lag_ms, should_settle) in enumerate(cases):
        store, auto = _book(tmp_path / str(index))
        auto.set_enabled(True)
        opened_at = 1_700_000_040_000
        opened = _open(auto, suggestion="COMPRA", entry_close=100.0, now_ms=opened_at)
        assert opened["opened"]["opened"] is True

        observed_at = opened_at + 60_000 + lag_ms
        settled = auto._settle_due(
            "BTCUSDT.OTC",
            110.0,
            observed_at,
            "1m",
            candle_open_time_ms=opened_at,
            candle_source="LIVE_WS",
            complete=True,
            integrity_ok=True,
        )
        if should_settle:
            assert len(settled) == 1
            assert settled[0]["result"] == "WIN"
            assert store.auto_account()["balance"] == 20.8
        else:
            assert settled == []
            assert len(store.open_auto_trades()) == 1
            assert store.auto_account()["balance"] == 20.0
        store.close()
