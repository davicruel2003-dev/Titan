"""GB-71: /api/candles sem bloqueio + quarentena móvel por bucket."""

import asyncio
import base64
import threading
import time

from fastapi.testclient import TestClient

from app import bucket_quarantine as bq
from app.candles import Candle, MinuteBuilder, aggregate, has_live_contiguous_tail
from app.filter_monitor import build_filter_monitor_report
from app.main import build_app
from app.store import Store

AUTH = {"Authorization": "Basic " + base64.b64encode(b"titan:titan-test-secret").decode()}
MIN = 60_000


def _seed(store, symbol, n, end_ms):
    for i in range(n):
        t0 = end_ms - (n - i) * MIN
        px = 100.0 + i * 0.01
        store.insert_candle(Candle(symbol=symbol, interval="1m", open_time_ms=t0, open=px, high=px + 0.5,
                                   low=px - 0.5, close=px + 0.1, volume=1.0, source="REST_HISTORICAL",
                                   received_at_ms=t0 + MIN, complete=True, integrity_ok=True))


def test_candles_serves_full_history_fast(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "c.db")
    now = int(time.time() * 1000)
    now -= now % MIN
    _seed(store, "BTCUSDT.OTC", 300, now)
    app = build_app(store)
    with TestClient(app) as client:
        t = time.perf_counter()
        r = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=AUTH)
        dt = time.perf_counter() - t
        assert r.status_code == 200
        assert len(r.json()["candles"]) == 300
        assert dt < 2.0


def test_candles_never_blocks_on_slow_rest_backfill(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "1")
    store = Store(tmp_path / "slow.db")
    app = build_app(store)
    with TestClient(app) as client:
        hub = app.state.hub
        calls = []

        async def slow_fetch(client_, symbol, interval, start, end):
            calls.append(symbol)
            await asyncio.sleep(20)
            return []

        monkeypatch.setattr("app.service.fetch_candles", slow_fetch)
        now = int(time.time() * 1000)
        now -= now % MIN
        _seed(store, "BTCUSDT.OTC", 1, now)  # só a vela ao vivo gravada
        for _ in range(3):
            t = time.perf_counter()
            r = client.get("/api/candles?symbol=BTCUSDT.OTC&interval=1m", headers=AUTH)
            dt = time.perf_counter() - t
            assert r.status_code == 200
            assert dt < 2.0, dt
        time.sleep(0.3)
        assert [s for s in calls if s == "BTCUSDT.OTC"] == ["BTCUSDT.OTC"], calls  # single-flight
        assert "BTCUSDT.OTC" in hub._candle_backfill_inflight


def test_backfill_stores_real_history_in_background(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "1")
    store = Store(tmp_path / "bg.db")
    app = build_app(store)
    with TestClient(app) as client:
        now = int(time.time() * 1000)
        now -= now % MIN

        async def fake_fetch(client_, symbol, interval, start, end):
            out = []
            for i in range(200):
                t0 = now - (201 - i) * MIN
                out.append(Candle(symbol=symbol, interval="1m", open_time_ms=t0, open=1.0, high=1.1, low=0.9,
                                  close=1.05, volume=1.0, source="REST_HISTORICAL", received_at_ms=t0 + MIN,
                                  complete=True, integrity_ok=True))
            return out

        monkeypatch.setattr("app.service.fetch_candles", fake_fetch)
        r = client.get("/api/candles?symbol=ADAUSDT.OTC&interval=1m", headers=AUTH)
        assert r.status_code == 200
        deadline = time.time() + 5
        n = 0
        while time.time() < deadline:
            n = len(client.get("/api/candles?symbol=ADAUSDT.OTC&interval=1m", headers=AUTH).json()["candles"])
            if n >= 200:
                break
            time.sleep(0.1)
        assert n >= 200


def test_closed_candle_processing_runs_off_event_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    app = build_app(Store(tmp_path / "off.db"))
    from app.service import Hub

    hub = Hub(Store(tmp_path / "off2.db"))
    seen = {}

    def fake_run(candles):
        seen["thread"] = threading.current_thread()

    hub._run_closed = fake_run

    async def main():
        await hub._run_closed_later([object()])
        return threading.current_thread()

    loop_thread = asyncio.run(main())
    assert seen["thread"] is not loop_thread


def _obs(store, i, result, symbol="ETHUSDT.OTC", tf="5m", d="VENDA", stage="VETOED_META", settled_at=None):
    t0 = 1_800_000_000_000 + i * 5 * MIN
    oid = store.add_filter_observation({
        "decided_at_ms": t0, "bucket_ms": t0, "symbol": symbol, "timeframe": tf, "direction": d,
        "stage": stage, "veto_reason": None, "meta_label_score": None, "mtf_score": None, "regime_state": None,
        "cert_positive": None, "cert_expectancy": None, "entry_close": 100.0, "horizon": 1,
        "due_at_ms": t0 + 5 * MIN, "trade_id": None,
    })
    if oid and result:
        store.settle_filter_observation(oid, result=result, hypothetical_pnl=0.8 if result == "WIN" else -1.0,
                                        settled_at_ms=settled_at if settled_at is not None else t0 + 5 * MIN,
                                        exit_close=99.0)
    return oid


def test_bucket_quarantine_two_consecutive_losses_and_recovery(tmp_path):
    store = Store(tmp_path / "q.db")
    base = dict(symbol="ETHUSDT.OTC", timeframe="5m", direction="VENDA", now_ms=0)
    _obs(store, 0, "WIN")
    assert not bq.bucket_quarantine_gate(store, **base)["quarantined"]
    _obs(store, 1, "LOSS")
    _obs(store, 2, "LOSS")
    g = bq.bucket_quarantine_gate(store, **base)
    assert g["quarantined"]
    assert "BUCKET_QUARANTINE" in g["reason"]
    # outro lado / outro prazo não é afetado
    assert not bq.bucket_quarantine_gate(store, "ETHUSDT.OTC", "5m", "COMPRA", 0)["quarantined"]
    assert not bq.bucket_quarantine_gate(store, "ETHUSDT.OTC", "1m", "VENDA", 0)["quarantined"]
    # sombras posteriores vencendo, mas antes do cooldown: continua bloqueado
    trig = 1_800_000_000_000 + 2 * 5 * MIN + 5 * MIN
    for k in range(3):
        _obs(store, 3 + k, "WIN", settled_at=trig + (k + 1) * MIN)
    assert bq.bucket_quarantine_gate(store, **base)["quarantined"]
    # após cooldown e recuperação das sombras: libera
    for k in range(3):
        _obs(store, 6 + k, "WIN", settled_at=trig + bq.COOLDOWN_MS + (k + 1) * MIN)
    assert not bq.bucket_quarantine_gate(store, **base)["quarantined"]


def test_bucket_quarantine_three_losses_rolling_below_half(tmp_path):
    store = Store(tmp_path / "q3.db")
    seq = ["LOSS", "WIN", "LOSS", "WIN"]
    for i, res in enumerate(seq):
        _obs(store, i, res, symbol="XRPUSDT.OTC")
    # 2 perdas alternadas -> não dispara
    assert not bq.bucket_quarantine_gate(store, "XRPUSDT.OTC", "5m", "VENDA", 0)["quarantined"]
    _obs(store, 4, "LOSS", symbol="XRPUSDT.OTC")
    # 3 perdas em 7 com acerto < 50%, sem perdas consecutivas
    g = bq.bucket_quarantine_gate(store, "XRPUSDT.OTC", "5m", "VENDA", 0)
    assert g["quarantined"]


def test_maybe_open_vetoes_quarantined_bucket_and_monitor_reports(tmp_path):
    store = Store(tmp_path / "mo.db")
    store.set_auto_enabled(True) if hasattr(store, "set_auto_enabled") else None
    from app.auto_paper import AutoPaper

    auto = AutoPaper(store)
    if not store.auto_enabled():
        import pytest
        pytest.skip("auto enable API differs")
    for i, res in enumerate(["LOSS", "LOSS"]):
        _obs(store, i, res)
    now = 1_800_000_000_000 + 100 * MIN
    res = auto._maybe_open(symbol="ETHUSDT.OTC", certified_signal="AGUARDAR", certified=False, suggestion="VENDA",
                           fresh=True, source="LIVE_WS", entry_close=100.0, now_ms=now, interval="5m", horizon=1,
                           complete=True, has_live_probability=True)
    assert res["opened"] is False
    assert res.get("veto_stage") == "VETOED_BUCKET"
    rep = build_filter_monitor_report(store)
    assert rep["bucket_quarantine"]["active_count"] >= 1
    assert any(b["bucket"] == "ETHUSDT.OTC:5m:VENDA" for b in rep["bucket_quarantine"]["active_buckets"])


def _item(symbol, *, p=0.55, ev=-0.1, meta="ENTER", cert=True, closed=False, verdict="AGUARDAR", expiry="5m"):
    return {
        "symbol": symbol, "market_closed": closed, "rank_prob": p, "confidence": 0.1, "ev": ev,