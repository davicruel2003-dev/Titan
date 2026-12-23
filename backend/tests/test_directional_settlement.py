import pytest

from app.auto_paper import AutoPaper
from app.candles import Candle, check_integrity
from app.service import Hub, backfill_directional_results, classify_directional_result, resolve_due_decisions
from app.store import Store


def _candle(symbol, open_time_ms, close, received_at_ms=None):
    return check_integrity(Candle(
        symbol, "1m", open_time_ms,
        close, close + 0.2, close - 0.2, close, 1.0,
        "LIVE_WS", received_at_ms or open_time_ms + 60_000,
    ))


@pytest.mark.parametrize(
    ("signal", "exit_close", "market_outcome", "directional_result", "sample_result"),
    [
        ("COMPRA", 101.0, "alta", "ACERTO", "WIN"),
        ("COMPRA", 99.0, "baixa", "ERRO", "LOSS"),
        ("VENDA", 101.0, "alta", "ERRO", "LOSS"),
        ("VENDA", 99.0, "baixa", "ACERTO", "WIN"),
        ("COMPRA", 100.0, "empate", "EMPATE", "TIE"),
    ],
)
def test_decision_resolution_separates_price_movement_from_directional_result(
    tmp_path, signal, exit_close, market_outcome, directional_result, sample_result
):
    store = Store(tmp_path / "directional.db")
    start = 1_700_000_000_000
    start -= start % 60_000
    entry_at = start + 60_000
    entry = _candle("BTCUSDT.OTC", start, 100.0)
    expiry = _candle("BTCUSDT.OTC", entry_at, exit_close)
    assert store.insert_candle(entry)
    assert store.insert_candle(expiry)
    decision_id = store.add_decision({
        "decided_at_ms": entry_at,
        "symbol": "BTCUSDT.OTC",
        "interval": "1m",
        "horizon": 1,
        "signal": signal,
        "p_up": 0.7 if signal == "COMPRA" else 0.3,
        "features": {"marker": "preserved"},
        "votes": [{"member": "trend", "direction": signal}],
        "justification": "regression fixture",
        "close_at_decision": 100.0,
    })

    assert resolve_due_decisions(store, expiry) == 1
    row = next(item for item in store.all_decisions() if item["id"] == decision_id)
    assert row["outcome"] == market_outcome
    assert row["directional_result"] == directional_result
    samples = store.learning_samples()
    assert len(samples) == 1
    assert samples[0]["trade_key"] == f"decision:{decision_id}"
    assert samples[0]["result"] == sample_result
    assert samples[0]["features"] == {"marker": "preserved"}
    assert resolve_due_decisions(store, expiry) == 0
    assert len(store.learning_samples()) == 1
    store.close()


def test_historical_directional_backfill_is_idempotent_and_preserves_market_outcome(tmp_path):
    store = Store(tmp_path / "historical-backfill.db")
    decision_id = store.add_decision({
        "decided_at_ms": 1_700_000_000_000,
        "symbol": "BTCUSDT.OTC",
        "interval": "1m",
        "horizon": 1,
        "signal": "COMPRA",
        "features": {"momentum": 0.7},
        "votes": [{"member": "trend", "direction": "COMPRA"}],
        "justification": "historical fixture",
        "close_at_decision": 100.0,
    })
    store.resolve_decision(
        decision_id, "alta", 101.0, 1_700_000_060_000,
        directional_result=None,
    )

    hub = Hub(store)
    first = hub.directional_backfill
    row = next(item for item in store.all_decisions() if item["id"] == decision_id)
    assert first == {"scanned": 1, "classified": 1, "learning_samples": 1}
    assert row["outcome"] == "alta"
    assert row["directional_result"] == "ACERTO"
    assert len(store.learning_samples()) == 1
    assert store.learning_samples()[0]["result"] == "WIN"

    second = backfill_directional_results(store)
    assert second == {"scanned": 0, "classified": 0, "learning_samples": 0}
    assert len(store.learning_samples()) == 1
    store.close()



def test_failed_learning_sample_is_recovered_after_directional_result_was_saved(tmp_path, monkeypatch):
    store = Store(tmp_path / "sample-retry.db")
    start = 1_700_000_000_000
    start -= start % 60_000
    entry_at = start + 60_000
    store.insert_candle(_candle("BTCUSDT.OTC", start, 100.0))
    expiry = _candle("BTCUSDT.OTC", entry_at, 101.0)
    store.insert_candle(expiry)
    decision_id = store.add_decision({
        "decided_at_ms": entry_at,
        "symbol": "BTCUSDT.OTC",
        "interval": "1m",
        "horizon": 1,
        "signal": "COMPRA",
        "features": {"momentum": 0.7},
        "votes": [],
        "close_at_decision": 100.0,
    })
    original_add_sample = store.add_learning_sample

    def transient_failure(_row):
        raise OSError("temporary SQLite write failure")

    monkeypatch.setattr(store, "add_learning_sample", transient_failure)
    assert resolve_due_decisions(store, expiry) == 1
    row = next(item for item in store.all_decisions() if item["id"] == decision_id)
    assert row["directional_result"] == "ACERTO"
    assert store.learning_samples() == []

    monkeypatch.setattr(store, "add_learning_sample", original_add_sample)
    recovered = backfill_directional_results(store)
    assert recovered == {"scanned": 1, "classified": 0, "learning_samples": 1}
    assert len(store.learning_samples()) == 1
    assert store.learning_samples()[0]["result"] == "WIN"
    assert backfill_directional_results(store) == {
        "scanned": 0, "classified": 0, "learning_samples": 0
    }
    store.close()


def test_await_signal_is_marked_without_directional_learning_sample(tmp_path):
    store = Store(tmp_path / "no-signal.db")
    start = 1_700_000_000_000
    start -= start % 60_000
    entry_at = start + 60_000
    store.insert_candle(_candle("BTCUSDT.OTC", start, 100.0))
    expiry = _candle("BTCUSDT.OTC", entry_at, 101.0)
    store.insert_candle(expiry)
    decision_id = store.add_decision({
        "decided_at_ms": entry_at, "symbol": "BTCUSDT.OTC",
        "interval": "1m", "horizon": 1, "signal": "AGUARDAR",
        "features": {}, "votes": [], "close_at_decision": 100.0,
    })

    assert resolve_due_decisions(store, expiry) == 1
    row = next(item for item in store.all_decisions() if item["id"] == decision_id)
    assert row["outcome"] == "sem_sinal"
    assert row["directional_result"] == "SEM_SINAL"
    assert store.learning_samples() == []
    store.close()


def test_losing_atomic_settlement_does_not_create_learning_or_audit_duplicates():
    start = 1_700_000_000_000
    start -= start % 60_000
    entry_at = start + 60_000
    row = {
        "id": 77,
        "decided_at_ms": entry_at,
        "symbol": "BTCUSDT.OTC",
        "interval": "1m",
        "horizon": 1,
        "signal": "COMPRA",
        "close_at_decision": 100.0,
        "features_json": "{}",
        "justification": "race fixture",
    }

    class LostRaceStore:
        def pending_decisions(self, _symbol):
            return [row]

        def candle_close_at(self, _symbol, close_at_ms):
            if close_at_ms == entry_at:
                return {"close": 100.0}
            if close_at_ms == entry_at + 60_000:
                return {"close": 101.0}
            return None

        def resolve_decision(self, *_args, **_kwargs):
            return False

        def add_learning_sample(self, _sample):
            raise AssertionError("não deve criar amostra sem vencer a liquidação")

        def audit(self, *_args, **_kwargs):
            raise AssertionError("não deve auditar liquidação duplicada")

    assert resolve_due_decisions(
        LostRaceStore(), _candle("BTCUSDT.OTC", entry_at, 101.0)
    ) == 0


def test_five_minute_decision_settles_on_exact_m1_expiry_boundary(tmp_path):
    store = Store(tmp_path / "five-minute-exact-expiry.db")
    five_minute = 300_000
    start = 1_700_000_000_000
    start -= start % five_minute
    entry_at = start + five_minute
    due_at = entry_at + five_minute

    # O candle M1 que fecha exatamente na entrada deve confirmar o preço do frame 5m.
    entry_m1 = _candle("BTCUSDT.OTC", entry_at - 60_000, 100.0)
    expiry_m1 = _candle("BTCUSDT.OTC", due_at - 60_000, 101.0)
    later_m1 = _candle("BTCUSDT.OTC", due_at, 105.0)
    for candle in (entry_m1, expiry_m1, later_m1):
        assert store.insert_candle(candle)

    decision_id = store.add_decision({
        "decided_at_ms": entry_at,
        "symbol": "BTCUSDT.OTC",
        "interval": "5m",
        "horizon": 1,
        "signal": "COMPRA",
        "features": {"snapshot": "5m"},
        "votes": [],
        "close_at_decision": 100.0,
    })

    # Um evento M1 anterior ao vencimento não pode liquidar a previsão.
    assert resolve_due_decisions(store, _candle("BTCUSDT.OTC", due_at - 120_000, 100.5)) == 0
    row = next(item for item in store.all_decisions() if item["id"] == decision_id)
    assert row["outcome"] == "pending"

    # O fechamento exato de M1 no limite de 5m determina o resultado, não a cotação posterior.
    assert resolve_due_decisions(store, expiry_m1) == 1
    row = next(item for item in store.all_decisions() if item["id"] == decision_id)
    assert row["outcome"] == "alta"
    assert row["close_at_horizon"] == 101.0
    assert row["resolved_at_ms"] == due_at
    assert row["directional_result"] == "ACERTO"
    store.close()


def test_decision_is_not_resolved_before_its_horizon_even_if_future_candle_is_present(tmp_path):
    store = Store(tmp_path / "premature.db")
    start = 1_700_000_000_000
    start -= start % 60_000
    entry_at = start + 60_000
    store.insert_candle(_candle("BTCUSDT.OTC", start, 100.0))
    early = _candle("BTCUSDT.OTC", entry_at, 101.0)
    store.insert_candle(early)
    decision_id = store.add_decision({
        "decided_at_ms": entry_at, "symbol": "BTCUSDT.OTC",
        "interval": "1m", "horizon": 2, "signal": "COMPRA",
        "features": {}, "votes": [], "close_at_decision": 100.0,
    })
    # A futura vela do vencimento existe no banco, mas o fluxo ainda está antes dela.
    due_at = entry_at + 120_000
    future = _candle("BTCUSDT.OTC", due_at - 60_000, 102.0)
    store.insert_candle(future)

    assert resolve_due_decisions(store, early) == 0
    row = next(item for item in store.all_decisions() if item["id"] == decision_id)
    assert row["outcome"] == "pending"
    assert store.learning_samples() == []
    assert resolve_due_decisions(store, future) == 1
    store.close()


def test_directional_classifier_is_explicit_for_invalid_values():
    assert classify_directional_result("COMPRA", "alta") == "ACERTO"
    assert classify_directional_result("VENDA", "alta") == "ERRO"
    assert classify_directional_result("AGUARDAR", "alta") == "SEM_SINAL"
    assert classify_directional_result("UNKNOWN", "alta") == "NAO_AVALIAVEL"


def _open_auto_trade(store, opened_at_ms, entry_close=100.0):
    store.ensure_auto()
    store.set_auto_enabled(True)
    return store.add_auto_trade({
        "symbol": "BTCUSDT.OTC",
        "direction": "COMPRA",
        "stake": 1.0,
        "label": "fixture",
        "certified": False,
        "payout_source": "SUPOSTO_NAO_AUTENTICADO",
        "payout_rate": 0.80,
        "payout_label": "fixture não autenticado",
        "opened_at_ms": opened_at_ms,
        "horizon": 1,
        "entry_close": entry_close,
        "interval": "1m",
        "signal_source": "LIVE_WS",
    })


def test_scanner_entry_requires_exact_closed_m1_candle_and_matching_price(tmp_path, monkeypatch):
    store = Store(tmp_path / "auto-entry-exact.db")
    store.ensure_auto()
    store.set_auto_enabled(True)
    auto = AutoPaper(store)
    monkeypatch.setattr("app.bucket_quarantine.bucket_quarantine_gate", lambda *args: {"quarantined": False})
    entry_at = 1_700_000_000_000 - (1_700_000_000_000 % 60_000)
    args = {
        "symbol": "BTCUSDT.OTC",
        "certified_signal": "AGUARDAR",
        "certified": False,
        "suggestion": "COMPRA",
        "fresh": True,
        "source": "LIVE_WS",
        "entry_close": 100.0,
        "now_ms": entry_at,
        "interval": "1m",
        "horizon": 1,
        "complete": True,
        "has_live_probability": True,
        "require_exact_entry": True,
    }
    missing = auto._maybe_open(**args)
    assert missing["opened"] is False
    assert "candle M1 fechado" in missing["reason"]

    store.insert_candle(_candle("BTCUSDT.OTC", entry_at - 60_000, 100.0))
    opened = auto._maybe_open(**args)
    assert opened["opened"] is True
    trade = store.open_auto_trades()[0]
    assert trade["opened_at_ms"] == entry_at
    assert trade["entry_close"] == 100.0
    assert trade["feed_fresh"] == 1
    store.close()


def test_auto_paper_settles_using_exact_expiry_candle_not_later_price(tmp_path):
    store = Store(tmp_path / "auto-exact.db")
    start = 1_700_000_000_000
    start -= start % 60_000
    entry_at = start + 60_000
    due_at = entry_at + 60_000
    store.insert_candle(_candle("BTCUSDT.OTC", start, 100.0))
    store.insert_candle(_candle("BTCUSDT.OTC", entry_at, 102.0))
    store.insert_candle(_candle("BTCUSDT.OTC", due_at, 103.0))
    _open_auto_trade(store, entry_at)
    auto = AutoPaper(store)

    settled = auto._settle_due("BTCUSDT.OTC", due_at + 60_000, "1m")
    trade = store.auto_trades(limit=1)[0]
    assert len(settled) == 1
    assert trade["result"] == "WIN"
    assert trade["exit_close"] == 102.0
    assert trade["closed_at_ms"] == due_at
    store.close()


def test_auto_paper_keeps_trade_open_when_exact_expiry_candle_is_missing(tmp_path):
    store = Store(tmp_path / "auto-missing-expiry.db")
    start = 1_700_000_000_000
    start -= start % 60_000
    entry_at = start + 60_000
    due_at = entry_at + 60_000
    store.insert_candle(_candle("BTCUSDT.OTC", start, 100.0))
    # Existe um candle posterior, mas não existe o candle do vencimento.
    store.insert_candle(_candle("BTCUSDT.OTC", due_at, 103.0))
    _open_auto_trade(store, entry_at)
    auto = AutoPaper(store)

    assert auto._settle_due("BTCUSDT.OTC", due_at + 120_000, "1m") == []
    trade = store.auto_trades(limit=1)[0]
    assert trade["result"] is None
    assert trade["closed_at_ms"] is None
    store.close()


def test_auto_paper_keeps_trade_open_when_entry_price_does_not_match_exact_candle(tmp_path):
    store = Store(tmp_path / "auto-entry-mismatch.db")
    start = 1_700_000_000_000
    start -= start % 60_000
    entry_at = start + 60_000
    due_at = entry_at + 60_000
    store.insert_candle(_candle("BTCUSDT.OTC", start, 100.0))
    store.insert_candle(_candle("BTCUSDT.OTC", entry_at, 102.0))
    _open_auto_trade(store, entry_at, entry_close=99.0)
    auto = AutoPaper(store)

    assert auto._settle_due("BTCUSDT.OTC", due_at, "1m") == []
    trade = store.auto_trades(limit=1)[0]
    assert trade["result"] is None
    store.close()


@pytest.mark.parametrize(
    ("direction", "result", "entry", "exit_close"),
    [
        ("COMPRA", "WIN", 100.0, float("nan")),
        ("COMPRA", "WIN", 100.0, float("inf")),
        ("COMPRA", "WIN", 0.0, 101.0),
        ("VENDA", "WIN", 100.0, 101.0),
        ("COMPRA", "LOSS", 100.0, 101.0),
        ("UNKNOWN", "WIN", 100.0, 99.0),
        ("COMPRA", "MAYBE", 100.0, 101.0),
    ],
)
def test_learning_sample_rejects_invalid_prices_and_inconsistent_labels(
    tmp_path, direction, result, entry, exit_close
):
    store = Store(tmp_path / "invalid-learning-sample.db")
    accepted = store.add_learning_sample({
        "trade_key": "decision:invalid",
        "recorded_at_ms": 1_700_000_000_000,
        "symbol": "BTCUSDT.OTC",
        "expiry": "1m",
        "method": "test",
        "direction": direction,
        "result": result,
        "features": {},
        "entry_close": entry,
        "exit_close": exit_close,
    })
    assert accepted is False
    assert store.learning_samples() == []
    store.close()


def test_learning_sample_accepts_directionally_consistent_tie(tmp_path):
    store = Store(tmp_path / "valid-learning-tie.db")
    assert store.add_learning_sample({
        "trade_key": "decision:tie",
        "recorded_at_ms": 1_700_000_000_000,
        "symbol": "BTCUSDT.OTC",
        "expiry": "1m",
        "method": "test",
        "direction": "VENDA",
        "result": "TIE",
        "features": {},
        "entry_close": 100.0,
        "exit_close": 100.0,
    }) is True
    assert len(store.learning_samples()) == 1
    store.close()


def test_decision_snapshot_round_trips_and_replays_same_engine_output(tmp_path):
    import json
    import numpy as np

    from app.engine import decide

    store = Store(tmp_path / "decision-snapshot.db")
    start = 1_700_000_000_000
    candles = []
    for index in range(60):
        close = 100.0 + index * 0.03 + (0.2 if index % 3 == 0 else -0.05)
        open_price = close - (0.08 if index % 2 else -0.04)
        candles.append({
            "symbol": "BTCUSDT.OTC",
            "interval": "1m",
            "open_time_ms": start + index * 60_000,
            "open": open_price,
            "high": max(open_price, close) + 0.1,
            "low": min(open_price, close) - 0.1,
            "close": close,
            "volume": float(index + 1),
            "source": "LIVE_WS",
            "received_at_ms": start + (index + 1) * 60_000,
            "complete": True,
            "integrity_ok": True,
            "issues": [],
            "sha256": f"fixture-{index}",
        })
    spec = {
        "weights": {
            "tendencia": 0.20,
            "candle": 0.15,
            "momentum": 0.20,
            "suporte_resistencia": 0.15,
            "pullback": 0.15,
        },
        "tau": 0.04,
        "horizon": 3,
        "timeframe": "5m",
    }

    def run(rows, asset_spec=None):
        return decide(
            "BTCUSDT.OTC",
            np.asarray([row["open"] for row in rows], dtype=float),
            np.asarray([row["high"] for row in rows], dtype=float),
            np.asarray([row["low"] for row in rows], dtype=float),
            np.asarray([row["close"] for row in rows], dtype=float),
            asset_spec or spec,
            1.0,
            allow_unlocked_paper=True,
        )

    original = run(candles)
    snapshot = {
        "schema": "decision_snapshot_v1",
        "close": candles[-1]["close"],
        "asset_spec_snapshot": spec,
        "n": len(candles),
        "candles": candles,
        "quality_snapshot": {
            "score": 1.0,
            "feed_connected": True,
            "feed_event_fresh": True,
            "frames_current": True,
            "frames_contiguous": True,
        },
    }
    decision_id = store.add_decision({
        "decided_at_ms": start + 60_000 * len(candles),
        "symbol": "BTCUSDT.OTC",
        "interval": "1m",
        "horizon": 1,
        "signal": original["signal"],
        "p_up": original["p_up"],
        "p_down": original["p_down"],
        "confidence": original["confidence"],
        "consensus": original["consensus"],
        "regime": original["regime"],
        "data_quality": 1.0,
        "justification": original["justification"],
        "features": snapshot,
        "votes": original["votes"],
        "close_at_decision": candles[-1]["close"],
    })
    row = next(item for item in store.all_decisions() if item["id"] == decision_id)
    recovered = json.loads(row["features_json"])
    replayed = run(recovered["candles"], recovered["asset_spec_snapshot"])

    assert recovered["schema"] == "decision_snapshot_v1"
    assert recovered["asset_spec_snapshot"] == spec
    assert recovered["n"] == 60
    assert recovered["candles"] == candles
    assert recovered["quality_snapshot"]["frames_contiguous"] is True
    assert replayed["signal"] == original["signal"]
    assert replayed["p_up"] == pytest.approx(original["p_up"])
    assert replayed["p_down"] == pytest.approx(original["p_down"])
    assert replayed["consensus"] == pytest.approx(original["consensus"])
    assert replayed["votes"] == original["votes"]
    store.close()



def test_directional_learning_sample_preserves_interval_and_horizon(tmp_path):
    from app.service import _record_directional_learning_sample

    store = Store(tmp_path / "directional-expiry.db")
    row = {
        "id": 901,
        "signal": "COMPRA",
        "symbol": "EURUSD.OTC",
        "interval": "5m",
        "horizon": 3,
        "close_at_decision": 1.1000,
        "close_at_horizon": 1.1010,
        "resolved_at_ms": 1_700_000_900_000,
        "features_json": "{}",
    }

    assert _record_directional_learning_sample(store, row, "ACERTO") is True
    samples = store.learning_samples()
    assert len(samples) == 1
    assert samples[0]["expiry"] == "5m:3"
    store.close()


def test_integrity_check_never_promotes_an_upstream_incomplete_candle():
    forming = Candle(
        "BTCUSDT.OTC", "1m", 1_700_000_000_000,
        100.0, 101.0, 99.0, 100.5, 1.0,
        "LIVE_WS", 1_700_000_060_000,
        complete=False,
    )
    checked = check_integrity(forming)
    assert checked.complete is False
    assert checked.integrity_ok is False
    assert "candle incompleto" in checked.issues


def test_contiguous_tail_rejects_upstream_incomplete_candle():
    from app.candles import has_contiguous_tail

    start = 1_700_000_000_000
    rows = [
        _candle("BTCUSDT.OTC", start, 100.0),
        _candle("BTCUSDT.OTC", start + 60_000, 100.1),
    ]
    rows[-1].complete = False
    assert has_contiguous_tail(rows, "1m", 2) is False
