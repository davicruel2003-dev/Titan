from app.volume_diagnostics import VolumeDiagnostics


def test_incremental_pattern_is_observed_without_classification():
    diag = VolumeDiagnostics()
    for i, value in enumerate((2.0, 3.0, 1.0)):
        diag.observe(60_000 + i * 1_000, value, 70_000 + i * 1_000)

    result = diag.snapshot()
    minute = result["minutes"][-1]
    assert minute["updates"] == 3
    assert minute["sum_received"] == 6.0
    assert minute["last_received"] == 1.0
    assert minute["decrease_count"] == 1
    assert result["semantics"].startswith("UNKNOWN")


def test_cumulative_pattern_is_observed_without_classification():
    diag = VolumeDiagnostics()
    for i, value in enumerate((2.0, 5.0, 9.0)):
        diag.observe(120_000 + i * 1_000, value, 130_000 + i * 1_000)

    minute = diag.snapshot()["minutes"][-1]
    assert minute["sum_received"] == 16.0
    assert minute["last_received"] == 9.0
    assert minute["net_change"] == 7.0
    assert minute["positive_delta_sum"] == 7.0
    assert minute["monotonic_non_decreasing"] is True


def test_repeats_invalid_values_and_bounded_window():
    diag = VolumeDiagnostics(max_samples=3)
    diag.observe(180_000, 4, 190_000)
    diag.observe(181_000, 4, 191_000)
    diag.observe(182_000, float("nan"), 192_000)
    diag.observe(183_000, 7, 193_000)
    diag.observe(184_000, 8, 194_000)

    result = diag.snapshot()
    assert result["sample_count"] == 3
    assert result["invalid_sample_count"] == 1
    assert result["window_limit"] == 3
    assert result["minutes"][-1]["repeat_count"] == 0
    assert [item["volume"] for item in result["last_samples"]] == [4.0, 7.0, 8.0]

def test_snapshot_is_safe_while_feed_is_appending():
    from concurrent.futures import ThreadPoolExecutor

    diag = VolumeDiagnostics(max_samples=128)

    def writer():
        for i in range(5000):
            diag.observe(60_000 + (i % 300) * 1000, float(i), 70_000 + i)
            if i % 97 == 0:
                diag.observe(60_000, float("nan"), 80_000 + i)

    def reader():
        snapshots = []
        for _ in range(500):
            snapshot = diag.snapshot(minutes=10)
            assert 0 <= snapshot["sample_count"] <= 128
            assert snapshot["window_limit"] == 128
            assert snapshot["invalid_sample_count"] >= 0
            snapshots.append(snapshot)
        return snapshots

    with ThreadPoolExecutor(max_workers=2) as pool:
        write_future = pool.submit(writer)
        read_future = pool.submit(reader)
        write_future.result(timeout=5)
        snapshots = read_future.result(timeout=5)

    final = diag.snapshot(minutes=10)
    assert final["sample_count"] == 128
    assert final["invalid_sample_count"] > 0
    assert len(snapshots) == 500


def test_missing_volume_is_not_treated_as_a_valid_zero():
    diag = VolumeDiagnostics()
    diag.observe(240_000, None, 250_000)
    diag.observe(241_000, "", 251_000)
    diag.observe(242_000, 0.0, 252_000)

    result = diag.snapshot()
    assert result["invalid_sample_count"] == 2
    assert result["sample_count"] == 1
    assert result["minutes"][-1]["sum_received"] == 0.0


def test_ws_parser_marks_missing_volume_while_preserving_zero_fallback():
    import json
    from app.xglobal import parse_ws_message

    parsed = parse_ws_message(json.dumps({
        "event": "symbol.price.update",
        "payload": {
            "pair": "BTCUSDT.OTC",
            "slot": "mybroker-8",
            "type": "otc",
            "time": 60_000,
            "openPrice": 1.0,
            "highPrice": 1.1,
            "lowPrice": 0.9,
            "closePrice": 1.0,
        },
    }))
    assert parsed["kind"] == "price"
    assert parsed["volume"] == 0.0
    assert parsed["volume_present"] is False


def test_hub_sends_missing_volume_to_diagnostics_without_changing_tick():
    from app.service import Hub

    class RecordingDiagnostics:
        def __init__(self):
            self.values = []

        def observe(self, time_ms, volume, received_at_ms, provider=None):
            self.values.append((volume, provider))

    class FakeBuilder:
        def update(self, micro, received_at_ms):
            return []

        def snapshot_forming(self):
            return {}

    symbol = "BTCUSDT.OTC"
    diagnostics = RecordingDiagnostics()
    hub = Hub.__new__(Hub)
    hub.last_rx = {}
    hub.volume_diagnostics = {symbol: diagnostics}
    hub.builders = {symbol: FakeBuilder()}
    hub._tick_listeners = []

    hub.on_price({
        "symbol": symbol,
        "time_ms": 60_000,
        "open": 1.0,
        "high": 1.1,
        "low": 0.9,
        "close": 1.0,
        "volume": 0.0,
        "volume_present": False,
        "provider": "xglobal-test",
    }, 70_000)

    assert diagnostics.values == [(None, "xglobal-test")]
