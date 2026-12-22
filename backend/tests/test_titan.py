import asyncio
import base64
import gzip
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.candles import Candle, MinuteBuilder, aggregate, check_integrity, has_contiguous_tail, session_day
from app.certify import approve_asset, asset_certificate
from app.champion import compare_promotion, should_open_cycle, should_suspend_asset
from app.committee import chair_arrays, classical_votes
from app.features import causal_matrix, vertical_labels
from app.hmm import fit_hmm, forward_filter
from app.main import build_app
from app.paper import PaperEngine
from app.planner import build_plan, correlated_block, hypothetical_ev, stake_for
from app.safety import (
    INSUFFICIENT,
    KellyLocked,
    MartingaleBlocked,
    SYNTHETIC_DATA,
    SafetyError,
    assert_no_stake_increase_after_loss,
    kelly_fraction,
)
from app.stats import deflated_sharpe, probabilistic_sharpe, wilson_interval
from app.store import Store
from app.service import Hub, resolve_due_decisions
from app.walkforward import purged_mask
from app.xglobal import guard_rest, parse_ws_message, rest_candle, subscribe_payload


def _series(n=120, drift=0.0, seed=1):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.01, n)))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) * 1.001
    low = np.minimum(open_, close) * 0.999
    volume = np.full(n, 10.0)
    times = np.arange(n) * 60_000 + 1_700_000_000_000
    return times, open_, high, low, close, volume


def test_safety_and_no_paid_llm_adapters():
    root = Path(__file__).resolve().parents[1] / "app"
    text = "\n".join(path.read_text() for path in root.glob("*.py"))
    for banned in ("api.openai.com", "api.anthropic.com", "api.x.ai"):
        assert banned not in text
    with pytest.raises(KellyLocked):
        kelly_fraction(0.6, 0.8)
    with pytest.raises(MartingaleBlocked):
        assert_no_stake_increase_after_loss(1.0, 2.0, True)


def test_integrity_and_aggregate_and_timezone():
    bad = check_integrity(Candle("BTCUSDT.OTC", "1m", 60_000, 1, 0.5, 2, 1, 1, "REST_HISTORICAL", 120_000))
    assert not bad.integrity_ok
    good = []
    start = 1_700_000_000_000
    start -= start % 300_000
    for i in range(5):
        price = 10 + i
        candle = check_integrity(
            Candle("BTCUSDT.OTC", "1m", start + i * 60_000, price, price + 0.2, price - 0.1, price + 0.1, 3, "REST_HISTORICAL", start + 6 * 60_000)
        )
        assert candle.integrity_ok
        good.append(candle)
    assert len(aggregate(good[:4], "5m")) == 0
    assert len(aggregate(good, "5m")) == 1
    before = int(datetime(2026, 1, 1, 2, 59, tzinfo=timezone.utc).timestamp() * 1000)
    after = int(datetime(2026, 1, 1, 3, 0, tzinfo=timezone.utc).timestamp() * 1000)
    assert session_day(before) == "2025-12-31"
    assert session_day(after) == "2026-01-01"


def test_store_rejects_synthetic_and_keeps_decision_features(tmp_path):
    store = Store(tmp_path / "t.db")
    candle = check_integrity(Candle("BTCUSDT.OTC", "1m", 60_000, 1, 1.1, 0.9, 1, 1, "REST_HISTORICAL", 120_000))
    assert store.insert_candle(candle)
    with pytest.raises(SafetyError):
        store.insert_candle(Candle("BTCUSDT.OTC", "1m", 120_000, 1, 1, 1, 1, 1, "SYNTHETIC_FIXTURE", 120_000, True, True))
    decision_id = store.add_decision(
        {"decided_at_ms": 1, "symbol": "BTCUSDT.OTC", "interval": "1m", "horizon": 1, "signal": "AGUARDAR", "features": {"a": 1}, "votes": []}
    )
    store.resolve_decision(decision_id, "alta", 1.2, 2)
    row = store.recent_decisions(1)[0]
    assert json.loads(row["features_json"])["a"] == 1
    assert SYNTHETIC_DATA == "PROHIBITED"


def test_causality_purge_and_hmm():
    times, open_, high, low, close, volume = _series()
    full = causal_matrix(times, open_, high, low, close, volume)
    part = causal_matrix(times[:70], open_[:70], high[:70], low[:70], close[:70], volume[:70])
    assert np.allclose(full[:70], part, equal_nan=True)
    changed = close.copy()
    changed[-1] = close[-1] * 3
    perturbed = causal_matrix(times, open_, high, low, changed, volume)
    assert np.allclose(full[:-1], perturbed[:-1], equal_nan=True)
    y = vertical_labels(close, 3)
    assert np.isnan(y[-3:]).all()
    mask = purged_mask(times, int(times[0]), int(times[40]), 3, 60_000, int(times[40]))
    assert not mask[37:].any()
    params = fit_hmm(np.diff(np.log(close[:60])))
    base = np.diff(np.log(close))
    a = forward_filter(base, params)
    bumped = base.copy()
    bumped[-1] = 2
    b = forward_filter(bumped, params)
    assert np.allclose(a[:-1], b[:-1], equal_nan=True)
    classical_votes(open_, high, low, close)


def test_chair_quorum_and_short_loss_does_not_suspend():
    dirs = np.array([[1, 1], [-1, 1], [0, 1], [1, -1], [-1, 1], [0, 0]], dtype=float)
    probs = np.where(dirs > 0, 0.7, np.where(dirs < 0, 0.3, 0.5))
    weights = np.ones(6)
    out = chair_arrays(dirs, probs, weights, tau=0.05, quorum=0.67, min_voters=3)
    assert out["signal"][0] == "AGUARDAR"
    assert should_suspend_asset(0, 4)["suspend"] is False
    assert should_open_cycle(now_ms=10, last_cycle_ms=0, new_resolved=1)[0] is False
    weak = compare_promotion({"n": 40, "hits": 24}, {"n": 40, "hits": 25})
    assert weak["promote"] is False
    strong = compare_promotion({"n": 80, "hits": 40}, {"n": 80, "hits": 60})
    assert strong["promote"] is True


def test_wilson_and_deflated_sharpe_example():
    interval = wilson_interval(80, 100)
    assert interval[0] < 0.8 < interval[1]
    sr = 2.5 / np.sqrt(250)
    dsr = probabilistic_sharpe(sr, 0.1132, 1250, -3, 10)
    assert dsr == pytest.approx(0.9004, abs=0.002)
    report = deflated_sharpe([1, 1, -1, 1], [0.1, 0.2, 0.0])
    assert report["kind"].startswith("DSR_UNITARIO")
    assert 0 <= report["dsr"] <= 1


def test_paper_blocks_unapproved_and_correlation(tmp_path):
    store = Store(tmp_path / "p.db")
    engine = PaperEngine(store)
    blocked = engine.try_open(
        decision_id=None, symbol="BTCUSDT.OTC", direction="COMPRA", approved=False,
        now_ms=1, horizon=1, entry_close=10, open_symbols=[], correlations={}, day_key="2026-12-11",
    )
    assert blocked["opened"] is False
    stake, _ = stake_for(20, 1, False)
    assert stake == pytest.approx(1)
    smaller, _ = stake_for(19, 1, True)
    assert smaller <= 1
    held, _note = stake_for(40, 0.5, True)
    assert held == pytest.approx(0.5)
    assert correlated_block("ETHUSDT.OTC", ["BTCUSDT.OTC"], {"BTCUSDT.OTC|ETHUSDT.OTC": 0.9}, 0.75)
    plan = build_plan(20, 1, False, [], [{"symbol": "BTCUSDT.OTC", "reason": "sem edge"}], {}, 0, 20, None, None)
    assert plan["max_positions"] == 0
    ev = hypothetical_ev(0.6, 0.8, 1)
    assert ev["label"] == "HIPOTÉTICO — NÃO AUTENTICADO"
    assert ev["used_for_certification"] is False
    cert = asset_certificate("BTCUSDT.OTC", 90, 100)
    assert cert["status"].startswith("NOT_CERTIFIED")
    assert approve_asset({"n": 10, "hits": 9, "wilson_lb": 0.6, "coverage": 0.1}, 10)["approved"] is False
    assert "1000" in engine.state([], [], {}, None)["mission_1000"]["reason"] or engine.state([], [], {}, None)["mission_1000"]["unlocked"] is False


def test_rest_guard_and_ws_parse():
    with pytest.raises(Exception):
        guard_rest("https://broker-api.mybrokerdev.com/trades")
    with pytest.raises(Exception):
        subscribe_payload("DOGEUSDT.OTC")
    parsed = parse_ws_message(json.dumps({
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC", "slot": "mybroker-8", "type": "otc", "time": 60_000,
            "openPrice": 1, "highPrice": 2, "lowPrice": 1, "closePrice": 1.5, "volume": 4, "provider": "mybroker",
        },
    }))
    assert parsed["kind"] == "price"
    ignored = parse_ws_message(json.dumps({"event": "symbol.price.update", "payload": {"pair": "DOGEUSDT.OTC", "slot": "mybroker-8", "type": "otc"}}))
    assert ignored["kind"] == "ignored"
    builder = MinuteBuilder("BTCUSDT.OTC")
    assert builder.update({"time_ms": 60_000, "open": 1, "high": 1.2, "low": 0.9, "close": 1.1, "volume": 1}, 70_000) == []
    closed = builder.update({"time_ms": 190_000, "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "volume": 1}, 200_000)
    assert closed == []  # barra de 60s ficou parcial e não pode virar candle completo
    assert 60_000 in builder.gaps
    assert 120_000 in builder.gaps


def test_api_and_android_shell(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "api.db")
    app = build_app(store)
    token = base64.b64encode(f"titan:{os.environ['APP_PASSWORD']}".encode()).decode()
    with TestClient(app, headers={"Authorization": f"Basic {token}"}) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "TITAN VISION AI" in page.text
        assert "#000000" in client.get("/static/app.css").text or "#000" in client.get("/static/app.css").text
        css = client.get("/static/app.css").text
        assert "min-height: 48px" in css
        assert client.get("/api/safety").json()["REAL_ORDERS"] == 0
        assert client.get("/api/safety").json()["LIVE_EXECUTION"] == "DISABLED"
        selected = client.post("/api/select", json={"symbol": "DOGEUSDT.OTC"}).json()
        assert selected["message"] == "ATIVO NÃO RECONHECIDO — GRÁFICO NÃO ALTERADO."
        assert selected["selected"] == "BTCUSDT.OTC"
        monitor = client.get("/api/state").json()["monitoring"]["monitoring"]
        assert monitor == "MONITORAMENTO INTERROMPIDO"
        cert = client.get("/api/certification").json()
        assert "NÃO AUTENTICADO" in cert["payout"]
        assert "NOT_CERTIFIED" in cert["global"]
    assert store._conn.execute("SELECT 1").fetchone()[0] == 1
    store.close()


def test_reconnect_watchdog_parse_roundtrip():
    async def scenario():
        from websockets.asyncio.server import serve
        import websockets
        from app.xglobal import XGlobalSocket

        seen = []

        async def handler(ws):
            async for raw in ws:
                msg = json.loads(raw)
                if msg.get("action") == "subscribe":
                    await ws.send(json.dumps({"type": "subscribed", "slot": "mybroker-8", "ticker": msg["pair"]}))
                    await ws.send(json.dumps({
                        "event": "symbol.price.update",
                        "payload": {
                            "pair": msg["pair"], "slot": "mybroker-8", "type": "otc", "time": 60_000,
                            "openPrice": 1, "highPrice": 1.1, "lowPrice": 0.9, "closePrice": 1, "volume": 1,
                        },
                    }))
                    await asyncio.sleep(0.2)
                    return

        server = await serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        socket = XGlobalSocket(
            lambda micro, ts: seen.append(micro),
            lambda status: None,
            url=f"ws://127.0.0.1:{port}",
            enforce_host=False,
        )
        socket.symbols = ["ADAUSDT.OTC"]
        task = asyncio.create_task(socket.run())
        await asyncio.sleep(0.8)
        socket.stop()
        task.cancel()
        server.close()
        await server.wait_closed()
        assert seen and seen[0]["symbol"] == "ADAUSDT.OTC"
        assert websockets.__version__

    asyncio.run(scenario())


@pytest.mark.parametrize("volume", [float("inf"), float("-inf"), float("nan"), -1.0, None])
def test_candle_volume_rejects_non_finite_or_negative(volume):
    candle = check_integrity(
        Candle("BTCUSDT.OTC", "1m", 60_000, 1, 1.1, 0.9, 1, volume, "REST_HISTORICAL", 120_000)
    )
    assert candle.integrity_ok is False
    assert "volume inválido" in candle.issues


def test_diagnostic_export_is_authenticated_and_read_only(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "diagnostic-test-password")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "diagnostics.db")
    candle = check_integrity(
        Candle("BTCUSDT.OTC", "1m", 60_000, 1, 1.1, 0.9, 1.05, 3.0, "REST_HISTORICAL", 120_000)
    )
    assert store.insert_candle(candle)
    store.add_decision(
        {
            "decided_at_ms": 60_000,
            "symbol": "BTCUSDT.OTC",
            "interval": "1m",
            "horizon": 1,
            "signal": "AGUARDAR",
            "features": {"feature_probe": 7},
            "votes": [],
        }
    )
    app = build_app(store)
    with TestClient(app) as client:
        before_changes = store._conn.total_changes
        unauthorized = client.get("/api/diagnostics/export")
        assert unauthorized.status_code == 401

        token = base64.b64encode(b"titan:diagnostic-test-password").decode()
        response = client.get(
            "/api/diagnostics/export",
            headers={"Authorization": f"Basic {token}"},
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/gzip")
        assert "attachment" in response.headers["content-disposition"]
        payload = json.loads(gzip.decompress(response.content))

        assert payload["schema_version"] == 1
        assert payload["tables"]["candles"]["row_count"] == 1
        assert payload["tables"]["candles"]["rows"][0]["symbol"] == "BTCUSDT.OTC"
        assert payload["tables"]["decisions"]["row_count"] == 1
        assert "paper_trades" in payload["tables"]
        assert "auto_trades" in payload["tables"]
        assert "learning_samples" in payload["tables"]
        assert "filter_observations" in payload["tables"]
        assert store._conn.total_changes == before_changes


def test_diagnostic_export_snapshot_does_not_block_writes(tmp_path):
    store = Store(tmp_path / "diagnostic-snapshot.db")
    original = check_integrity(
        Candle("BTCUSDT.OTC", "1m", 60_000, 1, 1.1, 0.9, 1.05, 3.0, "REST_HISTORICAL", 120_000)
    )
    added = check_integrity(
        Candle("BTCUSDT.OTC", "1m", 120_000, 1.05, 1.2, 1.0, 1.15, 4.0, "LIVE_WS", 180_000)
    )
    assert store.insert_candle(original)

    export = store.iter_diagnostic_export()
    first_chunk = next(export)
    assert first_chunk.startswith('{"schema_version":1')

    # A gravação precisa terminar enquanto o exportador ainda está aberto.
    with ThreadPoolExecutor(max_workers=1) as pool:
        write = pool.submit(store.insert_candle, added)
        assert write.result(timeout=2.0) is True

    payload = json.loads(first_chunk + "".join(export))
    snapshot_rows = payload["tables"]["candles"]["rows"]
    assert payload["tables"]["candles"]["row_count"] == 1
    assert len(snapshot_rows) == 1
    assert snapshot_rows[0]["open_time_ms"] == 60_000

    live_count = store._conn.execute("SELECT COUNT(*) FROM candles").fetchone()[0]
    assert live_count == 2



def test_diagnostic_export_snapshot_isolated_from_decision_writes(tmp_path):
    store = Store(tmp_path / "diagnostic-decisions.db")
    original_id = store.add_decision(
        {
            "decided_at_ms": 60_000,
            "symbol": "BTCUSDT.OTC",
            "interval": "1m",
            "horizon": 1,
            "signal": "AGUARDAR",
            "features": {"snapshot_marker": "original"},
            "votes": [],
        }
    )

    export = store.iter_diagnostic_export()
    first_chunk = next(export)  # Cria o snapshot antes das alterações concorrentes.

    def add_and_resolve():
        new_id = store.add_decision(
            {
                "decided_at_ms": 120_000,
                "symbol": "ETHUSDT.OTC",
                "interval": "1m",
                "horizon": 1,
                "signal": "AGUARDAR",
                "features": {"snapshot_marker": "new"},
                "votes": [],
            }
        )
        store.resolve_decision(original_id, "alta", 1.25, 180_000)
        return new_id

    with ThreadPoolExecutor(max_workers=1) as pool:
        new_id = pool.submit(add_and_resolve).result(timeout=2.0)

    payload = json.loads(first_chunk + "".join(export))
    snapshot = payload["tables"]["decisions"]
    assert snapshot["row_count"] == 1
    assert len(snapshot["rows"]) == 1
    assert snapshot["rows"][0]["id"] == original_id
    assert snapshot["rows"][0]["outcome"] == "pending"
    assert json.loads(snapshot["rows"][0]["features_json"]) == {
        "snapshot_marker": "original"
    }

    live = {row["id"]: row for row in store.recent_decisions(10)}
    assert len(live) == 2
    assert live[original_id]["outcome"] == "alta"
    assert live[new_id]["outcome"] == "pending"


def test_store_connection_closes_after_app_lifespan(tmp_path, monkeypatch):
    import importlib
    import sqlite3

    monkeypatch.setenv("TITAN_CONNECT", "0")
    main_module = importlib.import_module("app.main")
    monkeypatch.setattr(main_module, "DATA", tmp_path / "lifecycle.db")
    app = main_module.build_app()

    with TestClient(app):
        owned_store = app.state.hub.store
        assert owned_store._conn.execute("SELECT 1").fetchone()[0] == 1

    assert app.state.background.done()
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        owned_store._conn.execute("SELECT 1")


def test_injected_store_remains_open_after_app_lifespan(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "injected-lifecycle.db")
    app = build_app(store)

    with TestClient(app):
        assert store._conn.execute("SELECT 1").fetchone()[0] == 1

    assert store._conn.execute("SELECT 1").fetchone()[0] == 1
    store.close()


def test_hub_stop_waits_for_feed_task(tmp_path):
    from app.service import Hub, resolve_due_decisions

    async def scenario():
        hub = Hub(Store(tmp_path / "hub-stop.db"))
        task = asyncio.create_task(asyncio.sleep(30))
        hub.task = task
        await hub.stop()
        assert task.done()
        assert task.cancelled()
        assert hub.task is None
        hub.store.close()

    asyncio.run(scenario())


def test_rest_candle_rejects_missing_volume_but_accepts_explicit_zero():
    base = {
        "time": 60_000,
        "openPrice": 1.0,
        "highPrice": 1.1,
        "lowPrice": 0.9,
        "closePrice": 1.0,
    }
    missing = rest_candle(base, "BTCUSDT.OTC", "1m", 120_000)
    explicit_zero = rest_candle(
        {**base, "volume": 0.0}, "BTCUSDT.OTC", "1m", 120_000
    )

    assert missing.integrity_ok is False
    assert "volume inválido" in missing.issues
    assert explicit_zero.integrity_ok is True
    assert explicit_zero.volume == 0.0



def test_diagnostic_export_snapshot_can_resume_on_another_thread(tmp_path):
    store = Store(tmp_path / "diagnostic-thread-handoff.db")
    candle = check_integrity(
        Candle("BTCUSDT.OTC", "1m", 60_000, 1, 1.1, 0.9, 1.05, 3.0, "REST_HISTORICAL", 120_000)
    )
    assert store.insert_candle(candle)
    export = store.iter_diagnostic_export()

    # StreamingResponse pode pedir o próximo bloco em outra thread do pool.
    with ThreadPoolExecutor(max_workers=1) as first_pool:
        first_chunk = first_pool.submit(next, export).result(timeout=2.0)
    with ThreadPoolExecutor(max_workers=1) as second_pool:
        remaining = second_pool.submit(lambda: "".join(export)).result(timeout=2.0)

    payload = json.loads(first_chunk + remaining)
    assert payload["tables"]["candles"]["row_count"] == 1
    assert payload["tables"]["candles"]["rows"][0]["symbol"] == "BTCUSDT.OTC"
    store.close()


def test_probability_panel_distinguishes_historical_from_live(tmp_path):
    from app.service import Hub

    store = Store(tmp_path / "probability-source.db")
    hub = Hub(store)
    hub.probabilities = {
        "version": "test",
        "generated_at_ms": 1_700_000_000_000,
        "assets": {
            "BTCUSDT.OTC": {
                "1m": {
                    "p_up": 0.72,
                    "threshold": 0.60,
                    "method": "platt",
                    "interval": "1m",
                    "horizon": 1,
                }
            }
        },
    }
    hub.limit = {"survivors": ["BTCUSDT.OTC"]}
    historical = next(
        row for row in hub.probability_panel("1m")["rows"]
        if row["symbol"] == "BTCUSDT.OTC"
    )
    assert historical["probability_source"] == "HISTORICA"
    assert historical["live_probability"] is False
    assert historical["suggestion"] == "AGUARDAR"
    assert historical["p_up"] == pytest.approx(0.72)

    hub._live_p[("BTCUSDT.OTC", "1m")] = 0.61
    hub._live_p_at[("BTCUSDT.OTC", "1m")] = int(datetime.now(timezone.utc).timestamp() * 1000)
    hub._prob_cache.clear()
    live = next(
        row for row in hub.probability_panel("1m")["rows"]
        if row["symbol"] == "BTCUSDT.OTC"
    )
    assert live["probability_source"] == "AO_VIVO"
    assert live["live_probability"] is True
    assert live["p_up"] == pytest.approx(0.61)

    hub._live_p_at[("BTCUSDT.OTC", "1m")] -= 120_000
    hub._prob_cache.clear()
    stale = next(
        row for row in hub.probability_panel("1m")["rows"]
        if row["symbol"] == "BTCUSDT.OTC"
    )
    assert stale["probability_source"] == "HISTORICA"
    assert stale["live_probability"] is False
    assert stale["p_up"] == pytest.approx(0.72)
    assert stale["suggestion"] == "AGUARDAR"
    store.close()



def test_contiguous_tail_rejects_gap_between_rest_and_live_frames():
    start = 1_700_000_000_000
    start -= start % 300_000
    frames = [
        Candle("BTCUSDT.OTC", "5m", start + i * 300_000, 100, 101, 99, 100, 5, "REST_HISTORICAL", start + (i + 1) * 300_000)
        for i in range(29)
    ]
    live_start = start + 29 * 300_000 + 220 * 60_000
    frames.append(Candle(
        "BTCUSDT.OTC", "5m", live_start,
        100, 101, 99, 100, 5, "LIVE_WS", live_start + 300_000,
    ))
    assert has_contiguous_tail(frames, "5m", 30) is False


def test_decisions_resolve_without_paper_trade_using_exact_horizon_candle(tmp_path):
    store = Store(tmp_path / "exact-decision.db")
    start = 1_700_000_000_000
    start -= start % 300_000
    decision_id = store.add_decision({
        "decided_at_ms": start + 800,
        "symbol": "BTCUSDT.OTC",
        "interval": "5m",
        "horizon": 2,
        "signal": "COMPRA",
        "features": {"audit": True},
        "votes": [],
        "close_at_decision": 100.0,
    })
    entry = check_integrity(Candle(
        "BTCUSDT.OTC", "1m", start - 60_000,
        100, 101, 99, 100, 1, "LIVE_WS", start,
    ))
    exit_exact = check_integrity(Candle(
        "BTCUSDT.OTC", "1m", start + 9 * 60_000,
        100, 102, 99, 102, 1, "LIVE_WS", start + 10 * 60_000 + 500,
    ))
    later = check_integrity(Candle(
        "BTCUSDT.OTC", "1m", start + 10 * 60_000,
        102, 104, 101, 103, 1, "LIVE_WS", start + 11 * 60_000 + 500,
    ))
    assert store.insert_candle(entry)
    assert store.insert_candle(exit_exact)
    assert store.insert_candle(later)
    assert resolve_due_decisions(store, later) == 1
    row = store.recent_decisions(1)[0]
    assert row["id"] == decision_id
    assert row["outcome"] == "alta"
    assert row["close_at_horizon"] == 102.0
    assert row["resolved_at_ms"] == start + 10 * 60_000
    assert store.open_trades() == []
    store.close()


def test_decision_remains_pending_when_exact_horizon_candle_is_missing(tmp_path):
    store = Store(tmp_path / "missing-exact-decision.db")
    start = 1_700_000_000_000
    start -= start % 300_000
    store.add_decision({
        "decided_at_ms": start,
        "symbol": "BTCUSDT.OTC",
        "interval": "5m",
        "horizon": 1,
        "signal": "VENDA",
        "features": {},
        "votes": [],
        "close_at_decision": 100.0,
    })
    entry = check_integrity(Candle(
        "BTCUSDT.OTC", "1m", start - 60_000,
        100, 101, 99, 100, 1, "LIVE_WS", start,
    ))
    late = check_integrity(Candle(
        "BTCUSDT.OTC", "1m", start + 6 * 60_000,
        100, 103, 99, 103, 1, "LIVE_WS", start + 7 * 60_000,
    ))
    assert store.insert_candle(entry)
    assert store.insert_candle(late)
    assert resolve_due_decisions(store, late) == 0
    assert store.recent_decisions(1)[0]["outcome"] == "pending"
    store.close()


def test_hub_blocks_signal_when_current_timeframe_contains_a_historical_gap():
    start = 1_700_000_000_000
    start -= start % 300_000

    class FakeStore:
        def pending_decisions(self, symbol):
            return []

        def open_trades(self):
            return []

        def add_decision(self, payload):
            raise AssertionError("não deve gerar decisão atravessando uma lacuna")

    hub = object.__new__(Hub)
    hub.store = FakeStore()
    hub._touch_experimental = lambda candle: None
    hub._quality = lambda symbol: (1.0, True)
    hub.artifact = {"assets": {"BTCUSDT.OTC": {"timeframe": "5m"}}}
    old = [
        Candle("BTCUSDT.OTC", "5m", start + i * 300_000, 100, 101, 99, 100, 5, "REST_HISTORICAL", start + (i + 1) * 300_000)
        for i in range(29)
    ]
    live_start = start + 29 * 300_000 + 220 * 60_000
    old.append(Candle(
        "BTCUSDT.OTC", "5m", live_start,
        100, 101, 99, 100, 5, "LIVE_WS", live_start + 300_000,
    ))
    hub._frames = lambda symbol, interval: old
    hub._auto_consider = lambda candle, decision, fresh: None
    current_m1 = check_integrity(Candle(
        "BTCUSDT.OTC", "1m", live_start + 4 * 60_000,
        100, 101, 99, 100, 1, "LIVE_WS", live_start + 5 * 60_000,
    ))
    hub._on_closed_m1(current_m1)


def test_paper_settlement_uses_exact_m1_horizon_close_not_later_candle():
    start = 1_700_000_000_000
    start -= start % 300_000
    due = start + 600_000
    trade = {
        "id": 1, "decision_id": None, "symbol": "BTCUSDT.OTC",
        "opened_at_ms": start + 300_800, "horizon": 1,
        "entry_close": 100.0, "direction": "COMPRA", "stake": 1.0,
    }

    class FakeStore:
        def open_trades(self):
            return [trade]

        def candle_close_at(self, symbol, close_at_ms):
            if close_at_ms == start + 300_000:
                return {"close": 100.0}
            return None

    class FakePaper:
        def __init__(self):
            self.settled = []

        def settle(self, trade_row, close, settled_at, day_key):
            self.settled.append((trade_row["id"], close, settled_at))

    hub = object.__new__(Hub)
    hub.artifact = {"assets": {"BTCUSDT.OTC": {"timeframe": "5m"}}}
    hub.store = FakeStore()
    hub.paper = FakePaper()
    exact = Candle(
        "BTCUSDT.OTC", "1m", due - 60_000,
        100, 102, 99, 101, 1, "LIVE_WS", due + 900,
    )
    hub._settle_due(exact)
    assert hub.paper.settled == [(1, 101, due)]
    later = Candle(
        "BTCUSDT.OTC", "1m", due,
        101, 103, 100, 102, 1, "LIVE_WS", due + 60_900,
    )
    hub._settle_due(later)
    assert hub.paper.settled == [(1, 101, due)]


def test_ensure_recent_candles_requests_backfill_when_recent_history_has_gap():
    from app.service import Hub

    start = 1_700_000_000_000
    rows = [
        {
            "open_time_ms": start + i * 60_000 + (60_000 if i >= 80 else 0),
            "complete": 1,
            "integrity_ok": 1,
        }
        for i in range(120)
    ]

    class FakeStore:
        def candle_tip(self, symbol, interval):
            return len(rows), rows[-1]

        def recent_candles(self, symbol, interval, limit):
            return rows[-limit:]

    hub = object.__new__(Hub)
    hub.store = FakeStore()
    requested = []
    hub.request_candle_backfill = lambda symbol: requested.append(symbol) or True

    assert hub.ensure_recent_candles("BTCUSDT.OTC", 120) == 120
    assert requested == ["BTCUSDT.OTC"]


def test_ensure_recent_candles_skips_backfill_for_contiguous_recent_history():
    from app.service import Hub

    start = 1_700_000_000_000
    rows = [
        {
            "open_time_ms": start + i * 60_000,
            "complete": 1,
            "integrity_ok": 1,
        }
        for i in range(120)
    ]

    class FakeStore:
        def candle_tip(self, symbol, interval):
            return len(rows), rows[-1]

        def recent_candles(self, symbol, interval, limit):
            return rows[-limit:]

    hub = object.__new__(Hub)
    hub.store = FakeStore()
    requested = []
    hub.request_candle_backfill = lambda symbol: requested.append(symbol) or True

    assert hub.ensure_recent_candles("BTCUSDT.OTC", 120) == 120
    assert requested == []


def test_ensure_recent_candles_requests_backfill_when_first_candle_is_incomplete():
    from app.service import Hub

    start = 1_700_000_000_000
    rows = [
        {
            "open_time_ms": start + i * 60_000,
            "complete": 0 if i == 0 else 1,
            "integrity_ok": 1,
        }
        for i in range(120)
    ]

    class FakeStore:
        def candle_tip(self, symbol, interval):
            return len(rows), rows[-1]

        def recent_candles(self, symbol, interval, limit):
            return rows[-limit:]

    hub = object.__new__(Hub)
    hub.store = FakeStore()
    requested = []
    hub.request_candle_backfill = lambda symbol: requested.append(symbol) or True

    assert hub.ensure_recent_candles("BTCUSDT.OTC", 120) == 120
    assert requested == ["BTCUSDT.OTC"]


def test_ensure_recent_candles_requests_backfill_when_timestamp_is_invalid():
    from app.service import Hub

    start = 1_700_000_000_000
    rows = [
        {
            "open_time_ms": start + i * 60_000,
            "complete": 1,
            "integrity_ok": 1,
        }
        for i in range(120)
    ]
    rows[-1]["open_time_ms"] = None

    class FakeStore:
        def candle_tip(self, symbol, interval):
            return len(rows), rows[-1]

        def recent_candles(self, symbol, interval, limit):
            return rows[-limit:]

    hub = object.__new__(Hub)
    hub.store = FakeStore()
    requested = []
    hub.request_candle_backfill = lambda symbol: requested.append(symbol) or True

    assert hub.ensure_recent_candles("BTCUSDT.OTC", 120) == 120
    assert requested == ["BTCUSDT.OTC"]


def test_minute_builder_closes_only_on_the_next_consecutive_minute():
    builder = MinuteBuilder("BTCUSDT.OTC")
    first = {"time_ms": 60_000, "open": 1, "high": 1.2, "low": 0.9, "close": 1.1, "volume": 1}
    next_minute = {"time_ms": 120_000, "open": 1.1, "high": 1.3, "low": 1.0, "close": 1.2, "volume": 1}
    assert builder.update(first, 70_000) == []
    closed = builder.update(next_minute, 130_000)
    assert len(closed) == 1
    assert closed[0].open_time_ms == 60_000
    assert closed[0].complete is True
    assert builder.gaps == []


def test_minute_builder_discards_partial_minute_across_reconnect():
    builder = MinuteBuilder("BTCUSDT.OTC")
    first = {"time_ms": 60_000, "open": 1, "high": 1.2, "low": 0.9, "close": 1.1, "volume": 1}
    same_minute_after_reconnect = {"time_ms": 90_000, "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15, "volume": 1}
    next_minute = {"time_ms": 120_000, "open": 1.15, "high": 1.3, "low": 1.1, "close": 1.2, "volume": 1}
    assert builder.update(first, 70_000) == []
    builder.discard_forming_after_disconnect()
    assert builder.update(same_minute_after_reconnect, 95_000) == []
    assert builder.current is None
    assert builder.update(next_minute, 130_000) == []
    assert builder.current["open_time_ms"] == 120_000
    assert 60_000 in builder.gaps


@pytest.mark.parametrize("target,minutes", [("5m", 5), ("15m", 15), ("30m", 30), ("1h", 60)])
def test_aggregate_timeframes_require_every_minute_and_recover_after_gap(target, minutes):
    # Alinhado à hora para que o início também seja válido em H1.
    start = 1_700_002_800_000
    complete = [
        Candle(
            symbol="BTCUSDT.OTC",
            interval="1m",
            open_time_ms=start + i * 60_000,
            open=100.0 + i,
            high=101.0 + i,
            low=99.0 + i,
            close=100.5 + i,
            volume=1.0,
            source="LIVE_WS",
            received_at_ms=start + (i + 1) * 60_000,
            complete=True,
        )
        for i in range(minutes)
    ]
    assert len(aggregate(complete, target)) == 1

    # Um minuto ausente invalida o balde inteiro; nenhum agregado parcial é criado.
    missing = complete[: minutes // 2] + complete[minutes // 2 + 1 :]
    assert aggregate(missing, target) == []

    # Um novo balde completo após o gap volta a ser agregado normalmente.
    next_start = start + 2 * minutes * 60_000
    recovered = [
        Candle(
            symbol="BTCUSDT.OTC",
            interval="1m",
            open_time_ms=next_start + i * 60_000,
            open=200.0 + i,
            high=201.0 + i,
            low=199.0 + i,
            close=200.5 + i,
            volume=1.0,
            source="LIVE_WS",
            received_at_ms=next_start + (i + 1) * 60_000,
            complete=True,
        )
        for i in range(minutes)
    ]
    assert len(aggregate(recovered, target)) == 1


def test_store_recovers_candle_history_after_database_reopen(tmp_path):
    db_path = tmp_path / "restart-continuity.db"
    store = Store(db_path)
    start = 1_700_000_000_000
    candle = Candle(
        symbol="BTCUSDT.OTC",
        interval="1m",
        open_time_ms=start,
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.5,
        volume=1.0,
        source="REST_HISTORICAL",
        received_at_ms=start + 60_000,
        complete=True,
    )
    assert store.insert_candle(candle) is True
    store.close()

    reopened = Store(db_path)
    rows = reopened.recent_candles("BTCUSDT.OTC", "1m", 10)
    assert len(rows) == 1
    assert rows[0]["open_time_ms"] == start
    assert rows[0]["close"] == 100.5
    reopened.close()


def test_frames_never_promotes_persisted_incomplete_or_invalid_candles():
    from app.service import Hub

    start = 1_700_002_800_000
    base = {
        "symbol": "BTCUSDT.OTC",
        "interval": "1m",
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.5,
        "volume": 1.0,
        "source": "LIVE_WS",
        "received_at_ms": start + 60_000,
        "complete": 1,
        "integrity_ok": 1,
    }
    rows = [
        {**base, "open_time_ms": start},
        {**base, "open_time_ms": start + 60_000, "complete": 0},
        {**base, "open_time_ms": start + 120_000, "integrity_ok": 0},
    ]

    class FakeStore:
        def candle_tip(self, symbol, interval):
            return len(rows), rows[-1]["open_time_ms"]

        def candles(self, symbol, interval):
            return rows

    hub = object.__new__(Hub)
    hub.store = FakeStore()
    hub._frame_cache = {}
    frames = hub._frames("BTCUSDT.OTC", "1m")
    assert [item.open_time_ms for item in frames] == [start]


def test_backfill_persists_rest_history_and_audits_continuous_tail(tmp_path, monkeypatch):
    from app import service as service_module

    store = Store(tmp_path / "backfill-proof.db")
    hub = object.__new__(Hub)
    hub.store = store
    hub._candle_backfill_failed_at = {}
    hub._candle_backfill_inflight = {"BTCUSDT.OTC"}

    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    start = now - (now % 60_000) - 120 * 60_000
    candles = [
        Candle(
            symbol="BTCUSDT.OTC",
            interval="1m",
            open_time_ms=start + i * 60_000,
            open=100.0 + i,
            high=101.0 + i,
            low=99.0 + i,
            close=100.5 + i,
            volume=1.0,
            source="REST_HISTORICAL",
            received_at_ms=start + (i + 1) * 60_000,
            complete=True,
            integrity_ok=True,
        )
        for i in range(120)
    ]

    async def fake_fetch_candles(client, symbol, interval, start_ms, end_ms):
        assert symbol == "BTCUSDT.OTC"
        assert interval == "1m"
        return candles

    monkeypatch.setattr(service_module, "fetch_candles", fake_fetch_candles)
    asyncio.run(hub._backfill_symbol("BTCUSDT.OTC"))

    tail = store.recent_candles("BTCUSDT.OTC", "1m", 120)
    assert len(tail) == 120
    assert all(
        int(current["open_time_ms"]) - int(previous["open_time_ms"]) == 60_000
        for previous, current in zip(tail, tail[1:])
    )
    audits = store._conn.execute("SELECT kind, payload_json FROM audit ORDER BY rowid").fetchall()
    events = {row["kind"]: json.loads(row["payload_json"]) for row in audits}
    assert events["backfill_started"]["symbol"] == "BTCUSDT.OTC"
    assert events["backfill_completed"]["fetched_count"] == 120
    assert events["backfill_completed"]["inserted_count"] == 120
    assert events["backfill_completed"]["tail_contiguous"] is True
    assert "BTCUSDT.OTC" not in hub._candle_backfill_inflight
    assert "BTCUSDT.OTC" not in hub._candle_backfill_failed_at
    store.close()


def test_fetch_candles_windowed_splits_12h_history_and_deduplicates_boundaries(monkeypatch):
    from types import SimpleNamespace
    from app import service as service_module

    start = 1_800_000_000_000
    end = start + 12 * 60 * 60_000
    calls = []

    async def fake_fetch(client, symbol, interval, start_ms, end_ms):
        calls.append((start_ms, end_ms))
        # Simula uma resposta com timestamps repetidos; o coletor deve deduplicá-los.
        first = start_ms
        last = ((end_ms - 1) // 60_000) * 60_000
        points = [first, first, last]
        return [SimpleNamespace(open_time_ms=point) for point in points if start <= point < end]

    monkeypatch.setattr(service_module, "fetch_candles", fake_fetch)
    candles = asyncio.run(
        service_module.fetch_candles_windowed(object(), "BTCUSDT.OTC", "1m", start, end)
    )

    assert len(calls) == 2
    assert all((right - left) <= 6 * 60 * 60_000 for left, right in calls)
    timestamps = [candle.open_time_ms for candle in candles]
    assert timestamps == sorted(set(timestamps))
    assert timestamps[0] == start
    assert timestamps[-1] == end - 60_000


def test_fetch_candles_windowed_returns_all_720_m1_candles_in_12h(monkeypatch):
    from app import service as service_module

    start = 1_800_000_000_000
    end = start + 12 * 60 * 60_000
    calls = []

    async def fake_fetch(client, symbol, interval, start_ms, end_ms):
        calls.append((start_ms, end_ms))
        return [
            Candle(
                symbol=symbol,
                interval=interval,
                open_time_ms=opened,
                open=100.0,
                high=101.0,
                low=99.0,
                close=100.5,
                volume=1.0,
                source="REST_HISTORICAL",
                received_at_ms=opened + 60_000,
                complete=True,
                integrity_ok=True,
            )
            for opened in range(start_ms, end_ms, 60_000)
        ]

    monkeypatch.setattr(service_module, "fetch_candles", fake_fetch)
    candles = asyncio.run(
        service_module.fetch_candles_windowed(object(), "BTCUSDT.OTC", "1m", start, end)
    )

    assert len(calls) == 2
    assert [right - left for left, right in calls] == [6 * 3_600_000, 6 * 3_600_000]
    assert len(candles) == 720
    assert [c.open_time_ms for c in candles] == list(range(start, end, 60_000))
    assert len({c.open_time_ms for c in candles}) == 720


def test_fetch_candles_windowed_preserves_real_gaps_without_fabricating(monkeypatch):
    from app import service as service_module

    start = 1_800_000_000_000
    end = start + 12 * 60 * 60_000
    missing = start + 120 * 60_000

    async def fake_fetch(client, symbol, interval, start_ms, end_ms):
        return [
            Candle(
                symbol=symbol,
                interval=interval,
                open_time_ms=opened,
                open=100.0,
                high=101.0,
                low=99.0,
                close=100.5,
                volume=1.0,
                source="REST_HISTORICAL",
                received_at_ms=opened + 60_000,
                complete=True,
                integrity_ok=True,
            )
            for opened in range(start_ms, end_ms, 60_000)
            if opened != missing
        ]

    monkeypatch.setattr(service_module, "fetch_candles", fake_fetch)
    candles = asyncio.run(
        service_module.fetch_candles_windowed(object(), "BTCUSDT.OTC", "1m", start, end)
    )

    timestamps = [c.open_time_ms for c in candles]
    assert len(candles) == 719
    assert missing not in timestamps
    assert timestamps == sorted(set(timestamps))
    assert timestamps[120] - timestamps[119] == 120_000


def test_fetch_candles_windowed_aligns_start_and_rejects_unknown_interval(monkeypatch):
    from app import service as service_module

    calls = []

    async def fake_fetch(client, symbol, interval, start_ms, end_ms):
        calls.append((start_ms, end_ms))
        return []

    monkeypatch.setattr(service_module, "fetch_candles", fake_fetch)
    start = 1_800_000_000_001
    end = start + 180_000
    assert asyncio.run(
        service_module.fetch_candles_windowed(object(), "BTCUSDT.OTC", "1m", start, end)
    ) == []
    assert calls[0][0] == 1_800_000_060_000

    with pytest.raises(ValueError, match="intervalo inválido"):
        asyncio.run(
            service_module.fetch_candles_windowed(object(), "BTCUSDT.OTC", "unsupported", start, end)
        )


def test_hub_checks_real_candle_gaps_after_reconnect_but_not_first_connect(monkeypatch):
    from app import service as service_module

    symbol = "BTCUSDT.OTC"
    monkeypatch.setattr(service_module, "ASSETS", (symbol,))

    class FakeStore:
        def __init__(self):
            self.events = []

        def audit(self, kind, payload):
            self.events.append((kind, payload))

    hub = object.__new__(service_module.Hub)
    hub.store = FakeStore()
    hub.builders = {}
    hub._feed_connected_once = False
    requested = []
    hub.ensure_recent_candles = lambda asset, minimum: requested.append((asset, minimum)) or 120

    hub.on_status("CONECTADO")
    assert requested == []

    hub.on_status("RECONECTANDO")
    hub.on_status("CONECTADO")

    assert requested == [(symbol, 120)]
    assert any(kind == "reconnect_backfill_check_completed" for kind, _ in hub.store.events)


def test_candle_window_coverage_detects_provider_limit_and_internal_gaps():
    from app import service as service_module

    start = 1_800_000_000_000
    end = start + 12 * 60 * 60_000
    limited = [
        Candle(
            symbol="BTCUSDT.OTC",
            interval="1m",
            open_time_ms=opened,
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.5,
            volume=1.0,
            source="REST_HISTORICAL",
            received_at_ms=opened + 60_000,
            complete=True,
            integrity_ok=True,
        )
        for opened in range(start, start + 500 * 60_000, 60_000)
    ]

    coverage = service_module.candle_window_coverage(limited, "1m", start, end)
    assert coverage["expected_count"] == 720
    assert coverage["covered_count"] == 500
    assert coverage["missing_count"] == 220
    assert coverage["trailing_missing_count"] == 220
    assert coverage["max_missing_run"] == 220
    assert coverage["coverage_percent"] == pytest.approx(69.44)
    assert coverage["tail_contiguous"] is False

    complete = limited + [
        Candle(
            symbol="BTCUSDT.OTC",
            interval="1m",
            open_time_ms=opened,
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.5,
            volume=1.0,
            source="REST_HISTORICAL",
            received_at_ms=opened + 60_000,
            complete=True,
            integrity_ok=True,
        )
        for opened in range(start + 500 * 60_000, end, 60_000)
    ]
    full_coverage = service_module.candle_window_coverage(complete, "1m", start, end)
    assert full_coverage["missing_count"] == 0
    assert full_coverage["coverage_percent"] == 100.0
    assert full_coverage["tail_contiguous"] is True

    with_one_internal_gap = [c for c in complete if c.open_time_ms != start + 300 * 60_000]
    internal_coverage = service_module.candle_window_coverage(with_one_internal_gap, "1m", start, end)
    assert internal_coverage["missing_count"] == 1
    assert internal_coverage["interior_missing_count"] == 1
    assert internal_coverage["max_missing_run"] == 1
    assert internal_coverage["tail_contiguous"] is True


def test_startup_backfill_audits_incomplete_provider_coverage(monkeypatch):
    import httpx
    from app import service as service_module

    symbol = "BTCUSDT.OTC"
    start = 1_800_000_000_000
    end = start + 12 * 60 * 60_000
    monkeypatch.setattr(service_module, "ASSETS", (symbol,))
    monkeypatch.setattr(service_module.time, "time", lambda: end / 1000)

    class FakeClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)

    limited = [
        Candle(
            symbol=symbol,
            interval="1m",
            open_time_ms=opened,
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.5,
            volume=1.0,
            source="REST_HISTORICAL",
            received_at_ms=opened + 60_000,
            complete=True,
            integrity_ok=True,
        )
        for opened in range(start, start + 500 * 60_000, 60_000)
    ]

    async def fake_fetch(client, asset, interval, start_ms, end_ms):
        assert asset == symbol
        assert interval == "1m"
        assert start_ms == start
        assert end_ms == end
        return limited

    monkeypatch.setattr(service_module, "fetch_candles_windowed", fake_fetch)

    class FakeStore:
        def __init__(self):
            self.events = []

        def audit(self, kind, payload):
            self.events.append((kind, payload))

    hub = object.__new__(service_module.Hub)
    hub.store = FakeStore()
    hub._store_candles = lambda candles: len(candles)

    asyncio.run(hub.backfill())

    symbol_event = next(payload for kind, payload in hub.store.events if kind == "startup_backfill_symbol_completed")
    summary_event = next(payload for kind, payload in hub.store.events if kind == "startup_backfill_completed")
    assert symbol_event["missing_count"] == 220
    assert symbol_event["coverage_percent"] == pytest.approx(69.44)
    assert symbol_event["tail_contiguous"] is False
    assert summary_event["expected_count"] == 720
    assert summary_event["missing_count"] == 220
    assert summary_event["incomplete_symbols_count"] == 1
    assert summary_event["error_count"] == 0
