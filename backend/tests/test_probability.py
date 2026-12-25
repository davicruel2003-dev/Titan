import base64
import os

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.experimental import ExperimentalLedger
from app.features import causal_matrix, vertical_labels
from app.main import build_app
from app.paper import PaperEngine
from app.probability import (
    _fit_pair,
    calibrated_at,
    expected_value,
    monte_carlo,
    suggest,
    with_suggestion,
)
from app.safety import (
    EXTERNAL_FALLBACKS_DISABLED,
    KELLY,
    LIVE_EXECUTION,
    MARTINGALE,
    PAPER_ONLY,
    REAL_ORDERS,
    SHADOW_ONLY,
    SYNTHETIC_DATA,
    XGLOBAL_ONLY,
)
from app.store import Store


def _xy(n=360, seed=3):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) * 1.002
    low = np.minimum(open_, close) * 0.998
    volume = np.full(n, 5.0)
    times = np.arange(n, dtype=np.int64) * 60_000 + 1_700_000_000_000
    matrix = causal_matrix(times, open_, high, low, close, volume)
    from app.probability import FEATURE_INDEX

    return matrix[:, list(FEATURE_INDEX)], vertical_labels(close, 1)


def test_platt_calibrator_uses_supported_sklearn_regularization_parameter():
    rng = np.random.default_rng(91)
    x = rng.normal(size=(240, 4))
    logits = 1.2 * x[:, 0] - 0.7 * x[:, 1]
    y = (rng.random(240) < (1.0 / (1.0 + np.exp(-logits)))).astype(float)
    apply = _fit_pair(x[:160], y[:160], x[160:210], y[160:210], "platt")
    assert apply is not None
    predicted = apply(x[210:])
    assert predicted.shape == (30,)
    assert np.isfinite(predicted).all()
    assert ((predicted >= 0.0) & (predicted <= 1.0)).all()


def test_calibration_ignores_the_future():
    X, y = _xy()
    before = calibrated_at(X, y, 240, "platt")
    changed_x = X.copy()
    changed_x[250:] = 0
    changed_y = y.copy()
    changed_y[250:] = 1
    after = calibrated_at(changed_x, changed_y, 240, "platt")
    assert before == after
    assert 0.0 <= before <= 1.0


def test_suggestion_is_not_the_certified_signal():
    strong = suggest(0.70, 0.55, 0.80)
    assert strong["suggestion"] == "COMPRA"
    assert strong["certified"] is False
    shown = with_suggestion({"p_up": 0.70, "threshold": 0.55, "holdout_suggestions": {"n": 40, "hits": 22, "hit_rate": 0.55, "wilson95": [0.4, 0.7]}, "band": {"n": 0}}, 0.80)
    assert shown["suggestion"] == "COMPRA"
    assert shown["certified_signal"] == "AGUARDAR"
    assert shown["certified"] is False
    weak = suggest(0.53, 0.55, 0.80)
    assert weak["suggestion"] == "AGUARDAR"
    blocked = suggest(0.552, 0.52, 0.80)
    assert blocked["suggestion"] == "AGUARDAR"
    assert "break-even" in blocked["reason"]
    assert expected_value(0.5, 0.8) == pytest.approx(-0.1)


def test_experimental_ledger_is_separate(tmp_path):
    store = Store(tmp_path / "sep.db")
    paper = PaperEngine(store)
    ledger = ExperimentalLedger(store)
    before = store.account()["balance"]
    opened = ledger.try_open(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        now_ms=1_000,
        horizon=1,
        entry_close=10,
        interval="1m",
        payout_profit_fraction=0.8,
    )
    assert opened["opened"] is True
    assert store.account()["balance"] == before
    assert store.experimental_account()["balance"] == 20
    ledger.settle(store.open_experimental()[0], 9, 2_000)
    assert store.account()["balance"] == before
    assert store.experimental_account()["balance"] < 20
    assert store.experimental_account()["stake"] == 0.40
    paper_state = paper.state([], [], {}, None)
    assert paper_state["account"]["balance"] == before


def test_monte_carlo_is_deterministic():
    a = monte_carlo(0.55, 0.8, n_paths=40, max_steps=25, seed=7)
    b = monte_carlo(0.55, 0.8, n_paths=40, max_steps=25, seed=7)
    c = monte_carlo(0.55, 0.8, n_paths=40, max_steps=25, seed=8)
    assert a == b
    assert a["p_reach_1000"] != c["p_reach_1000"] or a["p_ruin"] != c["p_ruin"] or a["seed"] != c["seed"]
    assert 0.0 <= a["p_reach_120"] <= 1.0
    assert a["stake"] == 0.4
    assert "HIPOTÉTICO" in a["payout_label"]


def test_safety_controls_are_unchanged_and_public_api_is_closed(tmp_path):
    assert PAPER_ONLY == "ACTIVE"
    assert XGLOBAL_ONLY == "ACTIVE"
    assert SHADOW_ONLY is True
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert EXTERNAL_FALLBACKS_DISABLED is True
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert KELLY == "LOCKED_PENDING_80PCT_CERTIFICATION"
    app = build_app(Store(tmp_path / "api.db"))
    token = base64.b64encode(f"titan:{os.environ['APP_PASSWORD']}".encode()).decode()
    with TestClient(app, headers={"Authorization": f"Basic {token}"}) as client:
        assert client.post("/api/models/rollback", json={"version": "v0001"}).status_code == 403
        paths = client.get("/openapi.json").json()["paths"]
        for path in paths:
            assert "shell" not in path
            assert "exec" not in path
        page = client.get("/").text
        assert "localhost" not in page
        script = client.get("/static/app.js").text
        assert "localhost" not in script
        assert "window.location" in script
        assert 'protocol === "https:"' in script



def test_oos_trades_use_the_threshold_fitted_inside_each_fold(monkeypatch):
    from app import probability as model

    n = 260
    times = np.arange(n, dtype=np.int64) * 60_000
    close = np.arange(n, dtype=float) + 100.0
    monkeypatch.setattr(model, "causal_matrix", lambda *args: np.zeros((n, len(model.NAMES))))
    labels = np.resize(np.array([0.0, 1.0]), n)
    labels[125] = np.nan  # candle de saída atravessa uma lacuna no histórico
    monkeypatch.setattr(model, "vertical_labels", lambda values, horizon, **kwargs: labels.copy())
    monkeypatch.setattr(model, "split_bounds", lambda values: (0, 230 * 60_000, 240 * 60_000, int(values[-1])))
    folds = [
        {"train": (0, 80 * 60_000), "val_cal": (80 * 60_000, 100 * 60_000),
         "val_tau": (100 * 60_000, 120 * 60_000), "test": (120 * 60_000, 132 * 60_000)},
        {"train": (0, 140 * 60_000), "val_cal": (140 * 60_000, 160 * 60_000),
         "val_tau": (160 * 60_000, 180 * 60_000), "test": (180 * 60_000, 192 * 60_000)},
    ]
    monkeypatch.setattr(model, "make_folds", lambda *args: (folds, 0))
    monkeypatch.setattr(
        model, "purged_mask",
        lambda values, start, end, *args: (values >= start) & (values < end),
    )
    monkeypatch.setattr(
        model, "_rows",
        lambda X, y, mask: (np.zeros((100, len(model.FEATURE_INDEX))), np.resize(np.array([0.0, 1.0]), 100)),
    )
    monkeypatch.setattr(model, "_choose_method", lambda *args: "platt")
    monkeypatch.setattr(model, "_fit_pair", lambda *args: (lambda X: np.full(len(X), 0.70)))
    thresholds = iter([0.60, 0.90])
    monkeypatch.setattr(model, "_choose_tau", lambda *args: next(thresholds))

    trades = model.oos_trades(times, close, close + 1, close - 1, close, np.ones(n), "1m")
    trade_times = [row["time_ms"] for row in trades]
    expected_times = [int(times[i]) for i in range(120, 132) if i != 125]
    assert len(trades) == 11
    assert trade_times == expected_times
    assert all(row["direction"] == "COMPRA" for row in trades)


def test_suggestion_record_accepts_fold_specific_thresholds():
    from app.probability import suggestion_record

    result = suggestion_record(
        np.array([0.70, 0.70, 0.70, 0.70]),
        np.array([1.0, 0.0, 1.0, 0.0]),
        np.array([0.60, 0.90, 0.60, 0.90]),
    )
    assert result["n"] == 2
    assert result["hits"] == 2
    assert result["hit_rate"] == 1.0
    assert result["threshold"] is None
    assert result["threshold_mode"] == "fold_specific"


def test_neural_member_purges_labels_that_cross_training_boundary(monkeypatch):
    from research import run_study

    n = 200
    times = np.arange(n, dtype=np.int64) * 60_000
    monkeypatch.setattr(
        run_study,
        "split_bounds",
        lambda _times: (0, 160 * 60_000, 180 * 60_000, int(times[-1])),
    )
    captured = {}

    def fake_train(_spec, _channels, _labels, train_idx):
        captured["train_idx"] = train_idx.copy()
        return {"ok": False, "reason": "captured by regression test"}

    monkeypatch.setattr(run_study, "train_neural", fake_train)
    run_study._neural_member(
        {"seq_len": 32},
        np.zeros((n, 6), dtype=float),
        np.resize(np.array([0.0, 1.0]), n),
        times,
        "1m",
        3,
    )
    train_end = 40 * 60_000
    train_idx = captured["train_idx"]
    assert len(train_idx) > 0
    assert np.all(times[train_idx] + 3 * 60_000 < train_end)


def test_neural_architecture_search_purges_labels_before_validation(monkeypatch):
    from research import run_study

    n = 4000
    bar_ms = 5 * 60_000
    times = np.arange(n, dtype=np.int64) * bar_ms
    monkeypatch.setattr(
        run_study,
        "split_bounds",
        lambda _times: (0, 3000 * bar_ms, 3500 * bar_ms, int(times[-1])),
    )
    captured = []

    def fake_train(_spec, _channels, _labels, train_idx):
        captured.append(train_idx.copy())
        return {"ok": True}

    monkeypatch.setattr(run_study, "train_neural", fake_train)
    monkeypatch.setattr(
        run_study,
        "predict_neural",
        lambda _bundle, _channels, indices: np.full(len(indices), 0.5),
    )
    channels = np.zeros((n, 6), dtype=float)
    labels = np.resize(np.array([0.0, 1.0]), n)
    result = run_study.search_architectures(channels, labels, times)
    assert result["rows"]
    assert len(captured) == len(run_study.NEURAL_GRID)
    search_end = int(0.35 * (3000 * bar_ms))
    idx = np.where(times < search_end)[0]
    idx = idx[idx >= 48]
    validation_start = int(times[idx[int(len(idx) * 0.7)]])
    horizon_ms = 3 * bar_ms
    assert captured
    for train_idx in captured:
        assert len(train_idx) > 0
        assert np.all(times[train_idx] + horizon_ms < validation_start)



def test_vertical_labels_rejects_horizons_crossing_missing_candles():
    close = np.array([100.0, 101.0, 99.0, 102.0, 103.0])
    times = np.array([0, 60_000, 120_000, 240_000, 300_000], dtype=np.int64)

    one_minute = vertical_labels(close, 1, times=times, bar_ms=60_000)
    assert np.isnan(one_minute[2])  # 02:00 -> 04:00 crosses the missing 03:00 candle.
    assert one_minute[0] == 1.0
    assert one_minute[1] == 0.0

    two_minute = vertical_labels(close, 2, times=times, bar_ms=60_000)
    assert np.isnan(two_minute[1])  # The two-step label crosses the same gap.
    assert np.isnan(two_minute[2])


def test_vertical_labels_rejects_duplicate_or_misaligned_timestamp_steps():
    close = np.array([100.0, 101.0, 102.0, 103.0])
    times = np.array([0, 60_000, 60_000, 180_000], dtype=np.int64)
    labels = vertical_labels(close, 1, times=times, bar_ms=60_000)
    assert labels[0] == 1.0
    assert np.isnan(labels[1])
    assert np.isnan(labels[2])


def test_calibration_purges_training_labels_that_cross_calibration_boundary(monkeypatch):
    from app import probability as model

    n = 120
    X = np.column_stack([np.arange(n, dtype=float)] * len(model.FEATURE_INDEX))
    y = np.resize(np.array([0.0, 1.0]), n)
    captured = {}

    def capture_fit(x_train, y_train, x_cal, y_cal, method):
        captured["train_last"] = int(x_train[-1, 0])
        captured["cal_first"] = int(x_cal[0, 0])
        return lambda x: np.full(len(x), 0.6)

    monkeypatch.setattr(model, "_fit_pair", capture_fit)
    value = model.calibrated_at(X, y, 100, "platt")

    assert value == pytest.approx(0.6)
    assert captured["train_last"] + model.HORIZON < captured["cal_first"]


def test_certification_lock_does_not_score_next_row_across_a_candle_gap():
    from app.meta_labeling import evaluate_certification_lock

    frames = []
    for i in range(40):
        ts = i * 60_000
        if i >= 26:
            ts += 60_000
        close = 100.0 + i
        frames.append({
            "open_time_ms": ts,
            "open": close - 0.2,
            "high": close + 0.1,
            "low": close - 0.3,
            "close": close,
        })

    result = evaluate_certification_lock(
        symbol="BTCUSDT.OTC",
        timeframe="1m",
        frames=frames,
        payout=0.8,
        min_samples=1,
    )
    assert result["backtest_samples"] == 22
