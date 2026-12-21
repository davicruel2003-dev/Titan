"""Testes do cache de treinamento causal do Meta-Labeling."""

from __future__ import annotations

import numpy as np

import app.meta_labeling as meta
from app.candles import Candle


def _series(count: int = 90) -> list[Candle]:
    rng = np.random.default_rng(20261221)
    returns = rng.normal(0.0, 0.22, count)
    closes = 100.0 + np.cumsum(returns)
    start = 1_700_000_000_000
    candles = []
    previous = float(closes[0] - returns[0])
    for index, raw_close in enumerate(closes):
        close = float(raw_close)
        open_ = previous
        candles.append(
            Candle(
                symbol="BTCUSDT.OTC",
                interval="1m",
                open_time_ms=start + index * 60_000,
                open=open_,
                high=max(open_, close) + 0.08,
                low=min(open_, close) - 0.08,
                close=close,
                volume=1.0,
                source="LIVE_WS",
                received_at_ms=start + (index + 1) * 60_000,
            )
        )
        previous = close
    return candles


def test_meta_model_reuses_fit_until_training_samples_change(monkeypatch):
    meta._META_MODEL_CACHE.clear()
    scaler_fit_calls = 0
    classifier_fit_calls = 0
    original_scaler_fit = meta.StandardScaler.fit
    original_classifier_fit = meta.LogisticRegression.fit

    def counted_scaler_fit(self, *args, **kwargs):
        nonlocal scaler_fit_calls
        scaler_fit_calls += 1
        return original_scaler_fit(self, *args, **kwargs)

    def counted_classifier_fit(self, *args, **kwargs):
        nonlocal classifier_fit_calls
        classifier_fit_calls += 1
        return original_classifier_fit(self, *args, **kwargs)

    monkeypatch.setattr(meta.StandardScaler, "fit", counted_scaler_fit)
    monkeypatch.setattr(meta.LogisticRegression, "fit", counted_classifier_fit)

    candles = _series()
    first, warmup_first = meta._fit_online_meta_prob(
        candles, "COMPRA", 0.5, 0.5, 0.0, candles[-1].open_time_ms + 60_000
    )
    second, warmup_second = meta._fit_online_meta_prob(
        candles, "COMPRA", 0.5, 0.6, 1.0, candles[-1].open_time_ms + 120_000
    )

    assert not warmup_first and not warmup_second
    assert first is not None and second is not None
    assert scaler_fit_calls == 1
    assert classifier_fit_calls == 1

    last = candles[-1]
    next_close = last.close + 0.17
    candles.append(
        Candle(
            symbol=last.symbol,
            interval="1m",
            open_time_ms=last.open_time_ms + 60_000,
            open=last.close,
            high=max(last.close, next_close) + 0.08,
            low=min(last.close, next_close) - 0.08,
            close=next_close,
            volume=1.0,
            source="LIVE_WS",
            received_at_ms=last.open_time_ms + 120_000,
        )
    )
    updated, warmup_updated = meta._fit_online_meta_prob(
        candles, "COMPRA", 0.5, 0.6, 1.0, candles[-1].open_time_ms + 60_000
    )

    assert not warmup_updated
    assert updated is not None
    assert scaler_fit_calls == 2
    assert classifier_fit_calls == 2


def test_meta_model_cache_is_bounded_and_evicts_oldest(monkeypatch):
    class FakeScaler:
        def fit(self, values):
            return self

        def transform(self, values):
            return values

    class FakeClassifier:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def fit(self, values, labels):
            return self

    monkeypatch.setattr(meta, "StandardScaler", FakeScaler)
    monkeypatch.setattr(meta, "LogisticRegression", FakeClassifier)
    meta._META_MODEL_CACHE.clear()

    labels = np.array([0, 1], dtype=np.int64)
    oldest_key = None
    for index in range(meta._META_MODEL_CACHE_MAX + 1):
        features = np.array([[float(index), 0.0], [float(index) + 1.0, 1.0]])
        meta._fit_cached_meta_model(features, labels)
        if index == 0:
            oldest_key = next(iter(meta._META_MODEL_CACHE))

    assert meta._META_MODEL_CACHE_MAX == 64
    assert len(meta._META_MODEL_CACHE) == 64
    assert oldest_key not in meta._META_MODEL_CACHE
    meta._META_MODEL_CACHE.clear()
