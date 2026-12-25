import pytest

from app.store import Store
from app.filter_monitor import record_filter_observation


def _row(**overrides):
    row = {
        "decided_at_ms": 60_000,
        "bucket_ms": 60_000,
        "symbol": "BTCUSDT.OTC",
        "timeframe": "1m",
        "direction": "COMPRA",
        "stage": "OBSERVATION_ONLY",
        "entry_close": 100.0,
        "horizon": 1,
        "due_at_ms": 120_000,
    }
    row.update(overrides)
    return row


def test_store_rejects_non_finite_or_non_positive_shadow_entry_prices(tmp_path):
    store = Store(tmp_path / "invalid-entry.sqlite3")
    try:
        for invalid_price in (float("nan"), float("inf"), float("-inf"), 0.0, -1.0):
            with pytest.raises(ValueError, match="preço de entrada"):
                store.add_filter_observation(_row(entry_close=invalid_price))
        assert store.filter_observations_with_count(limit=10) == ([], 0)
    finally:
        store.close()


def test_store_rejects_boolean_prices_and_scores(tmp_path):
    store = Store(tmp_path / "boolean-numeric.sqlite3")
    try:
        with pytest.raises(ValueError, match="campos numéricos"):
            store.add_filter_observation(_row(entry_close=True))
        for field in ("meta_label_score", "mtf_score", "cert_expectancy"):
            with pytest.raises(ValueError, match="campos numéricos"):
                store.add_filter_observation(_row(**{field: True}))
        assert store.filter_observations_with_count(limit=10) == ([], 0)
    finally:
        store.close()


def test_store_rejects_non_finite_shadow_scores(tmp_path):
    store = Store(tmp_path / "invalid-metrics.sqlite3")
    try:
        for field in ("meta_label_score", "mtf_score", "cert_expectancy"):
            for invalid_value in (float("nan"), float("inf"), float("-inf")):
                with pytest.raises(ValueError, match=field):
                    store.add_filter_observation(_row(**{field: invalid_value}))
        assert store.filter_observations_with_count(limit=10) == ([], 0)
    finally:
        store.close()


def test_store_rejects_invalid_shadow_horizon_and_timestamps(tmp_path):
    store = Store(tmp_path / "invalid-time.sqlite3")
    try:
        with pytest.raises(ValueError, match="timestamps e horizonte"):
            store.add_filter_observation(_row(horizon=0))
        with pytest.raises(ValueError, match="timestamps e horizonte"):
            store.add_filter_observation(_row(due_at_ms=-1))
        with pytest.raises(ValueError, match="campos numéricos"):
            store.add_filter_observation(_row(horizon=1.5))
        with pytest.raises(ValueError, match="campos numéricos"):
            store.add_filter_observation(_row(decided_at_ms=60_000.5))
        assert store.filter_observations_with_count(limit=10) == ([], 0)
    finally:
        store.close()

def test_record_filter_observation_rejects_invalid_values_before_coercion(tmp_path):
    store = Store(tmp_path / "invalid-wrapper.sqlite3")
    base = {
        "decided_at_ms": 60_000,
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
    }
    try:
        for invalid_horizon in (0, -1, 1.5, True):
            with pytest.raises(ValueError):
                record_filter_observation(store, **base, horizon=invalid_horizon)
        for invalid_timestamp in (60_000.5, True):
            with pytest.raises(ValueError):
                record_filter_observation(store, **{**base, "decided_at_ms": invalid_timestamp})
        for invalid_price in (True, float("nan"), float("inf"), 0.0, -1.0):
            with pytest.raises(ValueError):
                record_filter_observation(store, **{**base, "entry_close": invalid_price})
        assert store.filter_observations_with_count(limit=10) == ([], 0)
    finally:
        store.close()


def test_record_filter_observation_rejects_unsupported_timeframe(tmp_path):
    store = Store(tmp_path / "invalid-timeframe.sqlite3")
    base = {
        "decided_at_ms": 60_000,
        "symbol": "BTCUSDT.OTC",
        "direction": "COMPRA",
        "stage": "OBSERVATION_ONLY",
        "veto_reason": None,
        "meta_label_score": None,
        "mtf_score": None,
        "regime_state": None,
        "cert_positive": None,
        "cert_expectancy": None,
        "entry_close": 100.0,
    }
    try:
        with pytest.raises(ValueError, match="timeframe inválido"):
            record_filter_observation(store, **base, timeframe="2m")
        assert store.filter_observations_with_count(limit=10) == ([], 0)
    finally:
        store.close()

