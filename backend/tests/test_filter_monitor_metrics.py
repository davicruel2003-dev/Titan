from app.filter_monitor import _metrics, build_filter_monitor_report
from app.store import Store


def test_metrics_exclude_ties_from_directional_accuracy():
    rows = [
        {"result": "WIN", "hypothetical_pnl": 0.8},
        {"result": "WIN", "hypothetical_pnl": 0.8},
        {"result": "LOSS", "hypothetical_pnl": -1.0},
        {"result": "EMPATE", "hypothetical_pnl": 0.0},
        {"result": "EMPATE", "hypothetical_pnl": 0.0},
        {"result": None, "hypothetical_pnl": None},
    ]

    metrics = _metrics(rows)

    assert metrics["trades"] == 5
    assert metrics["directional_trades"] == 3
    assert metrics["wins"] == 2
    assert metrics["losses"] == 1
    assert metrics["ties"] == 2
    assert metrics["directional_accuracy"] == 0.6667
    assert metrics["win_rate"] == 0.6667
    assert metrics["tie_rate"] == 0.4
    assert metrics["pnl"] == 0.6
    assert metrics["expectancy"] == 0.12
    assert metrics["pending"] == 1


def test_store_reports_total_filter_observation_count(tmp_path):
    store = Store(tmp_path / "monitor.sqlite3")
    try:
        sample, total = store.filter_observations_with_count(limit=10)
        assert sample == []
        assert total == 0
        store.add_filter_observation({
            "decided_at_ms": 60_000,
            "bucket_ms": 60_000,
            "symbol": "BTCUSDT.OTC",
            "timeframe": "1m",
            "direction": "COMPRA",
            "stage": "OBSERVATION_ONLY",
            "veto_reason": None,
            "meta_label_score": None,
            "mtf_score": None,
            "regime_state": None,
            "cert_positive": None,
            "cert_expectancy": None,
            "entry_close": 100.0,
            "horizon": 1,
            "due_at_ms": 120_000,
            "trade_id": None,
        })
        sample, total = store.filter_observations_with_count(limit=0)
        assert sample == []
        assert total == 1
    finally:
        store.close()


def test_monitor_report_exposes_total_and_sampled_history():
    class ReportStore:
        def filter_observations_with_count(self, limit=2000):
            return [], 2_345

        def filter_observations(self, limit=2000):
            return []

    report = build_filter_monitor_report(ReportStore())

    assert report["observation_history"] == {
        "total_records": 2_345,
        "sampled_records": 0,
        "sample_limit": 2_000,
        "truncated": True,
        "ordering": "newest_first",
    }


def test_filter_observations_order_by_decision_time_not_insert_id(tmp_path):
    store = Store(tmp_path / "monitor-order.sqlite3")
    try:
        def add(decided_at_ms, bucket_ms, symbol):
            store.add_filter_observation({
                "decided_at_ms": decided_at_ms,
                "bucket_ms": bucket_ms,
                "symbol": symbol,
                "timeframe": "1m",
                "direction": "COMPRA",
                "stage": "OBSERVATION_ONLY",
                "veto_reason": None,
                "meta_label_score": None,
                "mtf_score": None,
                "regime_state": None,
                "cert_positive": None,
                "cert_expectancy": None,
                "entry_close": 100.0,
                "horizon": 1,
                "due_at_ms": decided_at_ms + 60_000,
                "trade_id": None,
            })

        # A decisão mais antiga é inserida por último (ID maior).
        add(180_000, 180_000, "BTCUSDT.OTC")
        add(120_000, 120_000, "ETHUSDT.OTC")
        add(60_000, 60_000, "XRPUSDT.OTC")

        rows, total = store.filter_observations_with_count(limit=10)

        assert total == 3
        assert [row["decided_at_ms"] for row in rows] == [180_000, 120_000, 60_000]
        assert [row["symbol"] for row in rows] == [
            "BTCUSDT.OTC", "ETHUSDT.OTC", "XRPUSDT.OTC"
        ]
    finally:
        store.close()
