"""Varredura paper: limiar, pausa, stake fixa e auth."""

import base64

import pytest

from fastapi.testclient import TestClient

from app.auto_paper import UNCERTIFIED_LABEL
from app.candles import Candle
from app.safety import LIVE_EXECUTION, PAPER_ONLY, REAL_ORDERS, safety_snapshot
from app.scanner import PAUSE_MS, _finite_probability, _finite_threshold, pause_until, trend_alignment
from app.service import Hub
from app.store import Store

@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, 0.0),
        (0.5, 0.5),
        (1, 1.0),
        ("0.75", 0.75),
        (None, None),
        (True, None),
        ("inválido", None),
        (float("nan"), None),
        (float("inf"), None),
        (-0.01, None),
        (1.01, None),
    ],
)
def test_scanner_probability_input_is_finite_and_bounded(value, expected):
    assert _finite_probability(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.51, 0.51),
        (0.55, 0.55),
        (1, 1.0),
        (0.5, None),
        (True, None),
        (None, None),
        ("inválido", None),
        (float("nan"), None),
        (float("inf"), None),
        (1.01, None),
    ],
)
def test_scanner_threshold_input_is_finite_and_strictly_above_half(value, expected):
    assert _finite_threshold(value) == expected


PASSWORD = "titan-test-secret"


def _auth():
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _rising(store, symbol, n=400, now_ms=None, latest_source="LIVE_WS", latest_integrity_ok=True, historical_prefix=False):
    if now_ms is None:
        now_ms = 1_700_000_000_000
    now_ms = int(now_ms) - (int(now_ms) % 60_000)
    start = now_ms - n * 60_000
    for i in range(n):
        close = 100 + i * 0.4
        store.insert_candle(
            Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=start + i * 60_000,
                open=close - 0.1,
                high=close + 0.2,
                low=close - 0.3,
                close=close,
                volume=1,
                source=(latest_source if i == n - 1 else ("REST_HISTORICAL" if historical_prefix and i < n - 50 else "LIVE_WS")),
                received_at_ms=start + (i + 1) * 60_000,
                integrity_ok=latest_integrity_ok if i == n - 1 else True,
            )
        )


def _panel(high_symbol, p_high=0.72, p_low=0.40, threshold=0.55):
    from app.safety import ASSETS

    def panel(_interval):
        rows = []
        for symbol in ASSETS:
            p_up = p_high if symbol == high_symbol else p_low
            lower = max(0.01, p_up - 0.08)
            rows.append(
                {
                    "symbol": symbol,
                    "p_up": p_up,
                    "p_down": 1 - p_up,
                    "threshold": threshold,
                    "suggestion": "AGUARDAR",
                    "band": {"n": 80, "hit_rate": p_up, "wilson95": [lower, min(0.99, p_up + 0.08)]},
                }
            )
        return {"rows": rows}

    return panel


def _hub(tmp_path):
    hub = Hub(Store(tmp_path / "scan.db"))
    hub.probability_panel = _panel("BTCUSDT.OTC")
    return hub


def test_trend_and_pause_rules():
    assert trend_alignment({"1m": list(range(1, 40)), "5m": list(range(1, 40))}) == "UP"
    assert trend_alignment({"1m": list(range(40, 1, -1)), "5m": list(range(40, 1, -1))}) == "DOWN"
    assert trend_alignment({"1m": [5.0] * 40, "5m": list(range(1, 40))}) == "FLAT"
    now = 10_000_000
    losses = [
        {"id": i + 1, "symbol": "ETHUSDT.OTC", "result": "LOSS", "closed_at_ms": now - 1000 * (3 - i)}
        for i in range(3)
    ]
    assert pause_until(losses, "ETHUSDT.OTC", now) == losses[-1]["closed_at_ms"] + PAUSE_MS
    assert pause_until(losses, "ETHUSDT.OTC", losses[-1]["closed_at_ms"] + PAUSE_MS + 1) is None
    mixed = losses[:2] + [{"id": 9, "symbol": "ETHUSDT.OTC", "result": "WIN", "closed_at_ms": now}]
    assert pause_until(mixed, "ETHUSDT.OTC", now) is None


def test_qualified_asset_opens_fixed_stake_and_logs(tmp_path):
    hub = _hub(tmp_path)
    now = 1_700_100_000_000
    _rising(hub.store, "BTCUSDT.OTC", now_ms=now)
    hub.auto.set_enabled(True)
    hub.last_rx["BTCUSDT.OTC"] = now
    report = hub.scanner.scan(hub, now, force=True)
    opened = hub.store.open_auto_trades()
    assert len(opened) == 1
    assert opened[0]["stake"] == 1.0
    assert opened[0]["label"] == UNCERTIFIED_LABEL
    assert opened[0]["direction"] == "COMPRA"
    assert hub.auto.store.auto_account()["stake"] == 1.0
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "OPERANDO"
    assert btc["best_expiry"] in ("1m", "5m", "15m", "30m")
    assert report["global_state"] == "OPERANDO"
    assert report["real_orders"] == 0
    assert report["stake"] == 1.0
    entered = [row for row in hub.store.auto_decisions() if row["action"] == "ENTER"]
    assert len(entered) == 1
    assert entered[0]["p_up_1m"] == 0.72
    assert entered[0]["symbol"] == "BTCUSDT.OTC"
    again = hub.store.auto_decisions()
    hub.scanner.scan(hub, now + 5000, force=True)
    assert [row["id"] for row in again if row["action"] == "ENTER"] == [row["id"] for row in hub.store.auto_decisions() if row["action"] == "ENTER"]
    assert REAL_ORDERS == 0
    assert PAPER_ONLY == "ACTIVE"
    assert LIVE_EXECUTION == "DISABLED"


def test_scanner_blocks_rest_historical_tail_even_when_socket_is_recent(tmp_path):
    hub = _hub(tmp_path)
    now = 1_700_100_000_000
    _rising(hub.store, "BTCUSDT.OTC", now_ms=now, latest_source="REST_HISTORICAL")
    hub.auto.set_enabled(True)
    hub.last_rx["BTCUSDT.OTC"] = now
    report = hub.scanner.scan(hub, now, force=True)
    assert hub.store.open_auto_trades() == []
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "ESPERANDO"
    assert btc["reason"] == "feed atrasado"


def test_scanner_blocks_latest_candle_marked_integrity_invalid(tmp_path):
    hub = _hub(tmp_path)
    now = 1_700_100_000_000
    _rising(hub.store, "BTCUSDT.OTC", now_ms=now, latest_integrity_ok=False)
    hub.auto.set_enabled(True)
    hub.last_rx["BTCUSDT.OTC"] = now
    # O último evento inválido é descartado pelo Store; o último candle íntegro
    # passa a estar além da janela máxima de 120s no momento da varredura.
    scan_at = now + 120_001
    hub.last_rx["BTCUSDT.OTC"] = scan_at
    report = hub.scanner.scan(hub, scan_at, force=True)
    assert hub.store.open_auto_trades() == []
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "ESPERANDO"
    assert btc["reason"] == "feed atrasado"


def test_below_threshold_flat_trend_and_stale_feed_wait(tmp_path):
    hub = _hub(tmp_path)
    now = 1_700_100_000_000
    _rising(hub.store, "BTCUSDT.OTC", now_ms=now)
    hub.auto.set_enabled(True)
    hub.last_rx["BTCUSDT.OTC"] = now
    hub.probability_panel = _panel("BTCUSDT.OTC", p_high=0.40)
    report = hub.scanner.scan(hub, now, force=True)
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "ESPERANDO"
    assert btc["reason"] in ("probabilidade abaixo do limite", "E<=0", "rede e consenso discordam", "sem consenso")
    assert hub.store.open_auto_trades() == []
    assert report["global_state"] == "ESPERANDO"
    ada = next(row for row in report["ranked"] if row["symbol"] == "ADAUSDT.OTC")
    assert ada["state"] == "ESPERANDO"
    assert ada["reason"] in ("tendência indefinida", "sem preço real", "feed atrasado")
    hub.last_rx["BTCUSDT.OTC"] = now - 20_000
    hub.scanner._signature.clear()
    stale = hub.scanner.scan(hub, now + 4000, force=True)
    assert next(row for row in stale["ranked"] if row["symbol"] == "BTCUSDT.OTC")["reason"] == "feed atrasado"
    assert hub.store.open_auto_trades() == []


def test_three_losses_pause_then_resume_without_raising_stake(tmp_path):
    hub = _hub(tmp_path)
    start = 1_700_000_040_000
    _rising(hub.store, "BTCUSDT.OTC", now_ms=start)
    hub.auto.set_enabled(True)
    for i in range(3):
        opened = hub.auto.on_candle(
            symbol="BTCUSDT.OTC",
            certified_signal="AGUARDAR",
            certified=False,
            suggestion="COMPRA",
            fresh=True,
            source="LIVE_WS",
            entry_close=100.0,
            now_ms=start + i * 120_000,
            candle_open_time_ms=start + i * 120_000 - 60_000,
            interval="1m",
            horizon=1,
            complete=True,
            has_live_probability=True,
            integrity_ok=True,
        )
        assert opened["opened"]["opened"] is True
        assert opened["opened"]["stake"] == 1.0
        settled = hub.auto.on_candle(
            symbol="BTCUSDT.OTC",
            certified_signal="AGUARDAR",
            certified=False,
            suggestion="AGUARDAR",
            fresh=True,
            source="LIVE_WS",
            entry_close=90.0,
            now_ms=start + i * 120_000 + 60_000,
            has_live_probability=True,
            integrity_ok=True,
            candle_open_time_ms=((start + i * 120_000) // 60_000) * 60_000,
        )
        assert settled["settled"][0]["result"] == "LOSS"
    assert hub.auto.store.auto_account()["stake"] == 1.0
    last_loss = start + 2 * 120_000 + 60_000
    hub.last_rx["BTCUSDT.OTC"] = last_loss + 1000
    paused = hub.scanner.scan(hub, last_loss + 1000, force=True)
    btc = next(row for row in paused["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "PAUSADO"
    assert btc["reason"] == "pausa após 3 perdas seguidas"
    assert hub.store.open_auto_trades() == []
    hub.last_rx["BTCUSDT.OTC"] = last_loss + PAUSE_MS + 1000
    hub.scanner._signature.clear()
    resumed = hub.scanner.scan(hub, last_loss + PAUSE_MS + 1000, force=True)
    resumed_row = next(row for row in resumed["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert resumed_row["state"] == "ESPERANDO"
    assert resumed_row["reason"] == "stop diário 3%"
    assert hub.store.open_auto_trades() == []
    assert hub.auto.store.auto_account()["stake"] == 1.0


def test_scanner_endpoints_require_auth_and_csv_is_append_only(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    flags = safety_snapshot()
    app_store = Store(tmp_path / "api.db")
    from app.main import build_app

    app = build_app(app_store)
    with TestClient(app) as client:
        assert client.get("/api/scanner").status_code == 401
        assert client.get("/api/heartbeat").status_code == 401
        assert client.get("/api/auto/decisions.csv").status_code == 401
        assert client.get("/api/analysis").status_code == 401
        body = client.get("/api/scanner", headers=_auth()).json()
        assert body["global_state"] == "ESPERANDO"
        assert body["stake"] == 1.0
        assert body["real_orders"] == 0
        beat = client.get("/api/heartbeat", headers=_auth()).json()
        assert beat["ok"] is True and beat["paper_only"] is True
        analysis = client.get("/api/analysis", headers=_auth()).json()
        assert analysis["signal"] == "AGUARDAR"
        assert "não força COMPRA" in analysis["note"]
        csv_response = client.get("/api/auto/decisions.csv", headers=_auth())
        assert csv_response.status_code == 200
        assert csv_response.headers["content-type"].startswith("text/csv")
        assert csv_response.text.splitlines()[0].startswith("decided_at_ms,symbol,")
        assert client.get("/api/safety", headers=_auth()).json() == flags
        script = client.get("/static/app.js", headers=_auth()).text
        assert "Inteligência da IA" not in script
        assert "/api/heartbeat" in script
        assert "SUPOSITO" not in script
        assert "PAYOUT SUPOSTO 80%" in script



def test_scanner_blocks_historical_or_mixed_mtf_tail_even_with_live_latest_m1(tmp_path):
    hub = _hub(tmp_path)
    now = 1_700_100_000_000
    _rising(hub.store, "BTCUSDT.OTC", now_ms=now, historical_prefix=True)
    hub.auto.set_enabled(True)
    hub.last_rx["BTCUSDT.OTC"] = now
    report = hub.scanner.scan(hub, now, force=True)
    assert hub.store.open_auto_trades() == []
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["state"] == "ESPERANDO"
    assert btc["reason"] == "feed atrasado"



def test_hub_does_not_refresh_feed_or_volume_diagnostics_for_duplicate_tick(tmp_path):
    hub = Hub(Store(tmp_path / "duplicate.db"))
    symbol = "BTCUSDT.OTC"
    micro = {
        "symbol": symbol,
        "time_ms": 1_700_000_100_000,
        "open": 100.0, "high": 101.0, "low": 99.0,
        "close": 100.5, "volume": 2.0, "volume_present": True,
    }
    hub.on_price(micro, 1_700_000_101_000)
    first_rx = hub.last_rx[symbol]
    first_count = hub.volume_diagnostics[symbol].snapshot()["sample_count"]
    hub.on_price(dict(micro), 1_700_000_102_000)
    assert hub.last_rx[symbol] == first_rx
    assert hub.volume_diagnostics[symbol].snapshot()["sample_count"] == first_count



def test_scanner_fails_closed_when_model_threshold_is_invalid(tmp_path):
    hub = _hub(tmp_path)
    now = 1_700_100_000_000
    _rising(hub.store, "BTCUSDT.OTC", now_ms=now)
    hub.auto.set_enabled(True)
    hub.last_rx["BTCUSDT.OTC"] = now
    hub.probability_panel = _panel("BTCUSDT.OTC", threshold=float("nan"))

    report = hub.scanner.scan(hub, now, force=True)

    assert hub.store.open_auto_trades() == []
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["p_up"] is None
    assert btc["verdict"] == "AGUARDAR"
    assert btc["state"] == "ESPERANDO"



def test_scanner_fails_closed_when_model_probability_is_non_finite(tmp_path):
    hub = _hub(tmp_path)
    now = 1_700_100_000_000
    _rising(hub.store, "BTCUSDT.OTC", now_ms=now)
    hub.auto.set_enabled(True)
    hub.last_rx["BTCUSDT.OTC"] = now
    hub.probability_panel = _panel("BTCUSDT.OTC", p_high=float("nan"))

    report = hub.scanner.scan(hub, now, force=True)

    assert hub.store.open_auto_trades() == []
    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["p_up"] is None
    assert btc["verdict"] == "AGUARDAR"
    assert btc["state"] == "ESPERANDO"


def test_scanner_records_shadow_candidates_when_operate_is_off_without_opening_trades(tmp_path):
    hub = _hub(tmp_path)
    now = 1_700_100_000_000
    _rising(hub.store, "BTCUSDT.OTC", now_ms=now)
    hub.last_rx["BTCUSDT.OTC"] = now

    assert hub.auto.store.auto_enabled() is False
    balance_before = hub.auto.store.auto_account()["balance"]
    report = hub.scanner.scan(hub, now, force=True)

    btc = next(row for row in report["ranked"] if row["symbol"] == "BTCUSDT.OTC")
    assert btc["verdict"] == "COMPRA"
    assert btc["state"] == "ESPERANDO"
    assert btc["reason"] == "observação sombra; Operar desligado"
    assert hub.store.open_auto_trades() == []
    assert all(row["action"] != "ENTER" for row in hub.store.auto_decisions())
    observations = hub.store.filter_observations(limit=20)
    shadow = [row for row in observations if row["stage"] == "OBSERVATION_ONLY"]
    assert len(shadow) == 1
    assert shadow[0]["symbol"] == "BTCUSDT.OTC"
    assert shadow[0]["direction"] == "COMPRA"
    assert shadow[0]["result"] is None
    assert hub.auto.store.auto_account()["balance"] == balance_before
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
