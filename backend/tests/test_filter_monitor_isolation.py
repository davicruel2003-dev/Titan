from app.filter_monitor import settle_due_filter_observations


class FakeStore:
    def __init__(self, rows, candles, *, audit_fails=False):
        self.rows = rows
        self.candles = candles
        self.audit_events = []
        self.settled = []
        self.audit_fails = audit_fails

    def open_filter_observations(self, *, symbol):
        return self.rows

    def candle_close_at(self, symbol, close_at_ms):
        return self.candles.get((symbol, close_at_ms))

    def settle_filter_observation(self, observation_id, **kwargs):
        self.settled.append((observation_id, kwargs))

    def audit(self, event, payload):
        if self.audit_fails:
            raise RuntimeError("audit unavailable")
        self.audit_events.append((event, payload))


def test_bad_filter_observation_does_not_block_later_valid_observation():
    symbol = "BTCUSDT.OTC"
    t0 = 1_800_000_000_000
    rows = [
        {"id": 1, "timeframe": "1m", "due_at_ms": t0 + 60_000},
        {
            "id": 2, "timeframe": "1m", "due_at_ms": t0 + 120_000,
            "decided_at_ms": t0 + 60_000, "entry_close": 100.0,
            "direction": "COMPRA",
        },
    ]
    candles = {
        (symbol, t0 + 60_000): {"close": 100.0},
        (symbol, t0 + 120_000): {"close": 101.0},
    }
    store = FakeStore(rows, candles)

    settled = settle_due_filter_observations(
        store, symbol=symbol, now_ms=t0 + 120_000
    )

    assert settled == 1
    assert [item[0] for item in store.settled] == [2]
    assert store.audit_events == [(
        "filter_observation_settlement_error",
        {"symbol": symbol, "observation_id": 1, "error": "KeyError", "at_ms": t0 + 120_000},
    )]


def test_filter_observation_processing_continues_when_audit_also_fails():
    symbol = "BTCUSDT.OTC"
    t0 = 1_800_000_000_000
    rows = [
        {"id": 1, "timeframe": "1m", "due_at_ms": t0 + 60_000},
        {
            "id": 2, "timeframe": "1m", "due_at_ms": t0 + 120_000,
            "decided_at_ms": t0 + 60_000, "entry_close": 100.0,
            "direction": "COMPRA",
        },
    ]
    candles = {
        (symbol, t0 + 60_000): {"close": 100.0},
        (symbol, t0 + 120_000): {"close": 101.0},
    }
    store = FakeStore(rows, candles, audit_fails=True)

    settled = settle_due_filter_observations(
        store, symbol=symbol, now_ms=t0 + 120_000
    )

    assert settled == 1
    assert [item[0] for item in store.settled] == [2]
