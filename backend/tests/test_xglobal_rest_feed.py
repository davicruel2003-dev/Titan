"""Feed REST X Global somente leitura para sombra e scanner."""

from __future__ import annotations

import asyncio

from app.candles import Candle, has_xglobal_observed_contiguous_tail
from app import xglobal_rest_feed as feed


def _candle(i: int, source: str = "REST_HISTORICAL") -> Candle:
    t = 1_700_000_040_000 + i * 60_000
    return Candle(
        symbol="EURUSD.OTC",
        interval="1m",
        open_time_ms=t,
        open=1.0,
        high=1.1,
        low=0.9,
        close=1.05,
        volume=1.0,
        source=source,
        received_at_ms=t + 60_000,
        complete=True,
        integrity_ok=True,
    )


def test_rest_feed_disabled_under_pytest():
    assert feed.xglobal_rest_feed_enabled() is False


def test_observed_tail_accepts_rest_and_rejects_unknown():
    rest = [_candle(i) for i in range(21)]
    assert has_xglobal_observed_contiguous_tail(rest, "1m", 21)
    bad = [_candle(i, "SYNTHETIC") for i in range(21)]
    assert not has_xglobal_observed_contiguous_tail(bad, "1m", 21)



def test_poll_stores_closed_otc_and_marks_receipt(tmp_path, monkeypatch):
    from app.store import Store
    from app.collection_gate import SourceCategory, get_gate

    store = Store(tmp_path / "titan.db")
    now = 1_700_000_000_000 + 40 * 60_000
    sample = [_candle(i) for i in range(30)]
    calls = []

    async def fake_fetch(client, symbol, interval, start_ms, end_ms):
        calls.append(symbol)
        return [
            Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=c.open_time_ms,
                open=c.open,
                high=c.high,
                low=c.low,
                close=c.close,
                volume=c.volume,
                source="REST_HISTORICAL",
                received_at_ms=now,
                complete=True,
                integrity_ok=True,
            )
            for c in sample
        ]

    import app.service as service
    monkeypatch.setattr(service, "fetch_candles_windowed", fake_fetch)
    feed.LAST_REST_RX.clear()
    # Bloqueado por padrão: REST não é consultado e nada é gravado.
    blocked = asyncio.run(feed.poll_xglobal_rest_candles(store, now_ms=now))
    assert blocked["blocked"] is True and blocked["enabled"] is False
    assert calls == []
    assert store.candle_tip("EURUSD.OTC", "1m")[0] == 0

    # Persistência e deduplicação do poll preservadas com autorização explícita só de teste isolado.
    gate = get_gate()
    gate.grant_for_isolated_test(SourceCategory.MARKET_DATA)
    try:
        report = asyncio.run(feed.poll_xglobal_rest_candles(store, now_ms=now))
        assert report["domain"] == "XGLOBAL_OTC"
        assert report["inserted"] > 0
        import time
        assert feed.rest_feed_fresh("EURUSD.OTC", int(time.time() * 1000))
        count, tip = store.candle_tip("EURUSD.OTC", "1m")
        assert count == 30
        assert tip == sample[-1].open_time_ms
        again = asyncio.run(feed.poll_xglobal_rest_candles(store, now_ms=now))
        assert again["inserted"] == 0
    finally:
        gate.revoke_sync(reason="isolated_test_grant_end")
    calls.clear()
    after = asyncio.run(feed.poll_xglobal_rest_candles(store, now_ms=now))
    assert after["blocked"] is True
    assert calls == []
    assert store.candle_tip("EURUSD.OTC", "1m")[0] == 30  # armazenado continua legível
    store.close()
