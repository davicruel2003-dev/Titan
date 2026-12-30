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
    """Novo contrato: leitura de /api/candles nunca agenda backfill externo, mesmo com TITAN_CONNECT=1."""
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
            assert len(r.json()["candles"]) == 1  # dado armazenado continua legível
        time.sleep(0.3)
        assert calls == [], calls  # nenhum backfill REST iniciado pela leitura
        assert "BTCUSDT.OTC" not in getattr(hub, "_candle_backfill_inflight", set())
        assert hub.request_candle_backfill("BTCUSDT.OTC") is False


def test_backfill_stores_real_history_in_background(tmp_path, monkeypatch):
    """Novo contrato: GET /api/candles não dispara backfill; histórico já armazenado continua legível."""
    monkeypatch.setenv("TITAN_CONNECT", "1")
    store = Store(tmp_path / "bg.db")
    app = build_app(store)
    with TestClient(app) as client:
        now = int(time.time() * 1000)
        now -= now % MIN
        calls = []

        async def fake_fetch(client_, symbol, interval, start, end):
            calls.append(symbol)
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
        time.sleep(0.3)
        assert calls == []
        assert client.get("/api/candles?symbol=ADAUSDT.OTC&interval=1m", headers=AUTH).json()["candles"] == []

        # Histórico previamente armazenado (sem coleta) permanece legível pela mesma rota.
        history = asyncio.run(fake_fetch(None, "ADAUSDT.OTC", "1m", 0, 0))
        calls.clear()
        for c in history:
            store.insert_candle(c)
        body = client.get("/api/candles?symbol=ADAUSDT.OTC&interval=1m&limit=500", headers=AUTH).json()
        assert len(body["candles"]) >= 200
        assert calls == []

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
        "decision": {"verdict": verdict, "reason": "", "expiry": expiry},
        "meta_gate": {"meta_decision": meta, "mtf_confluence": {"mtf_score": 0.5}},
        "cert_lock": {"certified_positive": cert}, "probs": {"1m": p},
    }


def test_scanner_ranking_puts_clean_assets_above_vetoed_and_closed():
    from app.scanner import Scanner

    eth = _item("ETHUSDT.OTC", p=0.5857, ev=-0.1209, cert=False)   # CERT_LOCK, maior probabilidade
    eur = _item("EURUSD.OTC", p=0.5741, ev=-0.1399, meta="VETO")   # META_VETO
    xrp = _item("XRPUSDT.OTC", p=0.60, ev=0.05)                     # bucket em quarentena
    closed = _item("SOLUSDT.OTC", p=0.70, ev=0.2, closed=True)
    btc = _item("BTCUSDT.OTC", p=0.5114, ev=-0.1437)                # limpo, EV<=0
    ada = _item("ADAUSDT.OTC", p=0.5111, ev=-0.1196)                # limpo, EV<=0
    good = _item("GOOGLUSDT.OTC", p=0.52, ev=0.03)                  # limpo, EV>0
    wr = {"BTCUSDT.OTC": 0.731, "ADAUSDT.OTC": 0.60, "ETHUSDT.OTC": 0.389}
    qb = {"XRPUSDT.OTC:5m:COMPRA"}
    items = [eth, eur, xrp, closed, ada, btc, good]
    items.sort(key=lambda it: Scanner._rank_key(it, wr, qb, False) + (-it["rank_prob"], -it["confidence"], -it["ev"], it["symbol"]))
    order = [it["symbol"] for it in items]
    assert order[0] == "GOOGLUSDT.OTC", order
    assert order.index("BTCUSDT.OTC") < order.index("ADAUSDT.OTC"), order  # assertividade real 73% > 60%
    for clean in ("GOOGLUSDT.OTC", "BTCUSDT.OTC", "ADAUSDT.OTC"):
        for bad in ("ETHUSDT.OTC", "EURUSD.OTC", "XRPUSDT.OTC", "SOLUSDT.OTC"):
            assert order.index(clean) < order.index(bad), order
    assert order[-1] == "SOLUSDT.OTC", order


def test_minute_builder_rejects_out_of_order_ticks():
    from app.candles import MinuteBuilder

    builder = MinuteBuilder("BTCUSDT.OTC")
    builder.update({"time_ms": 1_700_000_040_000, "open": 100.0, "high": 101.0,
                    "low": 99.0, "close": 100.5, "volume": 1.0}, 1_700_000_040_100)
    snapshot = dict(builder.snapshot_forming())
    # Timestamp regressivo dentro do minuto não altera OHLCV.
    builder.update({"time_ms": 1_700_000_039_999, "open": 100.0, "high": 120.0,
                    "low": 80.0, "close": 90.0, "volume": 999.0}, 1_700_000_040_200)
    assert builder.snapshot_forming() == snapshot

    # Depois que o minuto avança, um evento do minuto anterior também é rejeitado.
    builder.update({"time_ms": 1_700_000_100_000, "open": 100.5, "high": 102.0,
                    "low": 100.0, "close": 101.0, "volume": 1.0}, 1_700_000_100_100)
    current = dict(builder.snapshot_forming())
    builder.update({"time_ms": 1_700_000_099_000, "open": 100.5, "high": 130.0,
                    "low": 70.0, "close": 80.0, "volume": 999.0}, 1_700_000_100_200)
    assert builder.snapshot_forming() == current



def test_aggregate_marks_mixed_provenance_and_refuses_live_tail():
    start = 1_700_000_100_000
    candles = [
        Candle(
            symbol="BTCUSDT.OTC", interval="1m", open_time_ms=start + i * MIN,
            open=100.0, high=101.0, low=99.0, close=100.5, volume=1.0,
            source="LIVE_WS" if i < 4 else "REST_HISTORICAL",
            received_at_ms=start + (i + 1) * MIN, complete=True, integrity_ok=True,
        )
        for i in range(5)
    ]
    result = aggregate(candles, "5m")
    assert len(result) == 1
    assert result[0].source == "MIXED"
    assert not has_live_contiguous_tail(result, "5m", 1)



def test_minute_builder_rejects_exact_duplicate_and_invalid_micro():
    builder = MinuteBuilder("BTCUSDT.OTC")
    micro = {
        "time_ms": 1_700_000_100_000,
        "open": 100.0, "high": 101.0, "low": 99.0,
        "close": 100.5, "volume": 2.0,
    }
    builder.update(micro, 1_700_000_101_000)
    assert builder.last_update_accepted is True
    assert builder.current["volume"] == 2.0

    builder.update(dict(micro), 1_700_000_102_000)
    assert builder.last_update_accepted is False
    assert builder.current["volume"] == 2.0

    invalid = dict(micro, time_ms=micro["time_ms"] + 1, high=98.0)
    builder.update(invalid, 1_700_000_103_000)
    assert builder.last_update_accepted is False
    assert builder.current["volume"] == 2.0
