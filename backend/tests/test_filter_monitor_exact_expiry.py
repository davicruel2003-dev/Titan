from types import SimpleNamespace

from app.filter_monitor import settle_due_filter_observations


class MemoryStore:
    def __init__(self, rows):
        self.rows = [dict(row) for row in rows]
        self.settled = []

    def open_filter_observations(self, symbol=None):
        return [
            row for row in self.rows
            if row.get("result") is None and (symbol is None or row["symbol"] == symbol)
        ]

    def settle_filter_observation(self, obs_id, *, result, hypothetical_pnl, settled_at_ms, exit_close):
        self.settled.append({
            "id": obs_id,
            "result": result,
            "hypothetical_pnl": hypothetical_pnl,
            "settled_at_ms": settled_at_ms,
            "exit_close": exit_close,
        })


def _obs(due_at_ms=60_000, timeframe="1m"):
    return {
        "id": 1,
        "symbol": "BTCUSDT.OTC",
        "timeframe": timeframe,
        "direction": "COMPRA",
        "entry_close": 100.0,
        "due_at_ms": due_at_ms,
        "result": None,
    }


def _candle(*, open_time_ms=0, close=101.0, source="LIVE_WS", complete=True,
            integrity_ok=True, received_at_ms=None, symbol="BTCUSDT.OTC", interval="1m"):
    return SimpleNamespace(
        symbol=symbol,
        interval=interval,
        open_time_ms=open_time_ms,
        close=close,
        source=source,
        complete=complete,
        integrity_ok=integrity_ok,
        received_at_ms=(open_time_ms + 60_000 if received_at_ms is None else received_at_ms),
    )


def test_shadow_observation_settles_only_on_exact_due_m1_close():
    store = MemoryStore([_obs(due_at_ms=120_000)])
    candles = [
        _candle(open_time_ms=0, close=999.0),
        _candle(open_time_ms=60_000, close=101.5),
    ]

    count = settle_due_filter_observations(
        store, symbol="BTCUSDT.OTC", exit_candles=candles, now_ms=120_000
    )

    assert count == 1
    assert store.settled[0]["result"] == "WIN"
    assert store.settled[0]["exit_close"] == 101.5


def test_shadow_observation_does_not_use_latest_price_after_due_time():
    store = MemoryStore([_obs(due_at_ms=60_000)])
    candles = [_candle(open_time_ms=120_000, close=80.0)]

    count = settle_due_filter_observations(
        store, symbol="BTCUSDT.OTC", exit_candles=candles, now_ms=180_000
    )

    assert count == 0
    assert store.settled == []


def test_shadow_observation_rejects_non_live_or_invalid_due_candle():
    invalid_candles = [
        _candle(source="REST_HISTORICAL"),
        _candle(complete=False),
        _candle(integrity_ok=False),
        _candle(received_at_ms=180_001),
        _candle(symbol="ETHUSDT.OTC"),
        _candle(interval="5m"),
    ]
    for candle in invalid_candles:
        store = MemoryStore([_obs()])
        count = settle_due_filter_observations(
            store, symbol="BTCUSDT.OTC", exit_candles=[candle], now_ms=60_000
        )
        assert count == 0
        assert store.settled == []


def test_shadow_observation_accepts_receive_lag_boundaries():
    for lag in (-5_000, 120_000):
        store = MemoryStore([_obs()])
        candle = _candle(received_at_ms=60_000 + lag)
        count = settle_due_filter_observations(
            store, symbol="BTCUSDT.OTC", exit_candles=[candle], now_ms=60_000
        )
        assert count == 1



def test_shadow_observation_rejects_non_finite_or_non_positive_close():
    for close in (float("nan"), float("inf"), 0.0, -1.0):
        store = MemoryStore([_obs()])
        count = settle_due_filter_observations(
            store, symbol="BTCUSDT.OTC", exit_candles=[_candle(close=close)], now_ms=60_000
        )
        assert count == 0
        assert store.settled == []


def test_shadow_observation_rejects_conflicting_candles_for_same_close():
    store = MemoryStore([_obs()])
    candles = [
        _candle(close=101.0),
        _candle(close=99.0),
    ]
    count = settle_due_filter_observations(
        store, symbol="BTCUSDT.OTC", exit_candles=candles, now_ms=60_000
    )
    assert count == 0
    assert store.settled == []
