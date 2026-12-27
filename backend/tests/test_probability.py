import base64
import os

import numpy as np
import app.probability as probability_module
import pytest
from fastapi.testclient import TestClient

from app.experimental import ExperimentalLedger
from app.features import causal_matrix, vertical_labels
from app.main import build_app
from app.protocol import DAY_MS
from app.paper import PaperEngine
from app.probability import (
    calibrated_at,
    expected_value,
    monte_carlo,
    MIN_LIVE_CALIBRATION_BARS,
    suggest,
    suggestion_record_by_threshold,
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


def test_labels_require_contiguous_candles_across_the_full_horizon():
    times = np.array([0, 60_000, 180_000, 240_000, 300_000], dtype=np.int64)
    close = np.array([100.0, 101.0, 102.0, 103.0, 104.0])

    one_bar = probability_module._labels_on_contiguous_bars(times, close, 1, 60_000)
    two_bars = probability_module._labels_on_contiguous_bars(times, close, 2, 60_000)

    assert np.isfinite(one_bar[0])
    assert np.isnan(one_bar[1])
    assert np.isnan(two_bars[0])
    assert np.isnan(two_bars[1])
    assert np.isfinite(two_bars[2])


@pytest.mark.parametrize("bar_ms", [60_000, 300_000, 900_000])
def test_latest_probability_applies_timeframe_gap_validation(monkeypatch, bar_ms):
    n = 110
    times = np.arange(n, dtype=np.int64) * bar_ms
    times[55:] += bar_ms
    values = np.linspace(100.0, 110.0, n)
    captured = {}
    monkeypatch.setattr(
        probability_module, "causal_matrix",
        lambda *_args, **_kwargs: np.ones((n, len(probability_module.FEATURE_INDEX))),
    )
    def capture(_X, y, _t, _method):
        captured["labels"] = y.copy()
        return 0.5
    monkeypatch.setattr(probability_module, "calibrated_at", capture)

    result = probability_module.latest_probability(
        times, values, values, values, values, values, bar_ms=bar_ms
    )

    assert result == 0.5
    assert np.isnan(captured["labels"][54])
    assert np.isfinite(captured["labels"][55])


def test_labels_reject_non_monotonic_or_duplicate_timestamps():
    close = np.array([100.0, 101.0, 102.0])
    duplicate = probability_module._labels_on_contiguous_bars(
        np.array([0, 60_000, 60_000]), close, 1, 60_000
    )
    out_of_order = probability_module._labels_on_contiguous_bars(
        np.array([0, 120_000, 60_000]), close, 1, 60_000
    )
    assert np.isnan(duplicate).all()
    assert np.isnan(out_of_order).all()


@pytest.mark.parametrize(
    "times",
    [
        np.array([0.0, 60_000.5, 120_000.0]),
        np.array([0.0, np.nan, 120_000.0]),
        np.array([0.0, np.inf, 120_000.0]),
        np.array(["0", "bad", "120000"]),
        np.array([False, True, False]),
    ],
)
def test_labels_fail_closed_on_malformed_timestamps(times):
    close = np.array([100.0, 101.0, 102.0])
    result = probability_module._labels_on_contiguous_bars(times, close, 1, 60_000)
    assert np.isnan(result).all()


@pytest.mark.parametrize(
    "horizon,bar_ms",
    [
        (0, 60_000),
        (-1, 60_000),
        (True, 60_000),
        (1.5, 60_000),
        (1, 0),
        (1, -60_000),
        (1, False),
        (1, 60_000.5),
    ],
)
def test_labels_reject_invalid_horizon_or_bar_duration(horizon, bar_ms):
    with pytest.raises(ValueError):
        probability_module._labels_on_contiguous_bars(
            np.array([0, 60_000, 120_000]), np.array([100.0, 101.0, 102.0]), horizon, bar_ms
        )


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


def test_calibration_ignores_the_future():
    X, y = _xy()
    t = 240
    before = calibrated_at(X, y, t, "platt")
    changed_x = X.copy()
    # Future feature rows must not affect the prediction at t.
    changed_x[t + 1 :] = 0
    changed_y = y.copy()
    # Labels whose outcome window reaches t or later are not eligible for training.
    changed_y[t - 1 :] = 1 - changed_y[t - 1 :]
    after = calibrated_at(changed_x, changed_y, t, "platt")
    assert before == after
    assert 0.0 <= before <= 1.0


@pytest.mark.parametrize(
    "X,y,t",
    [
        (np.ones((3, 2)), np.ones(2), 1),
        (np.ones((3, 2)), np.ones(3), -1),
        (np.ones((3, 2)), np.ones(3), 3),
        (np.ones((3, 2)), np.ones(3), True),
        (np.ones((3, 2)), np.ones(3), 1.5),
        (np.ones((3, 2)), np.array(["bad", "1", "0"]), 1),
        (np.ones((3, 2)), np.ones(3), "1"),
    ],
)
def test_calibrated_at_fails_closed_on_malformed_inputs(X, y, t):
    assert calibrated_at(X, y, t, "platt") == 0.5



def test_oos_trades_use_threshold_from_their_own_fold(monkeypatch):
    n = 220
    times = np.arange(n, dtype=np.int64) * 60_000
    close = np.linspace(100.0, 120.0, n)
    values = np.ones(n)
    folds = [
        {"train": (0, 60_000), "val_cal": (60_000, 120_000), "val_tau": (120_000, 180_000), "test": (0, 900_000)},
        {"train": (0, 60_000), "val_cal": (60_000, 120_000), "val_tau": (120_000, 180_000), "test": (1_200_000, 2_100_000)},
    ]
    monkeypatch.setattr(probability_module, "FEATURE_INDEX", [0])
    monkeypatch.setattr(probability_module, "HORIZON", 1)
    monkeypatch.setattr(probability_module, "causal_matrix", lambda *args, **_kwargs: np.ones((n, 1)))
    labels = np.ones(n, dtype=float)
    labels[2] = np.nan
    monkeypatch.setattr(probability_module, "vertical_labels", lambda *_args: labels)
    monkeypatch.setattr(probability_module, "split_bounds", lambda _times: (0, 1, 2, n))
    monkeypatch.setattr(probability_module, "make_folds", lambda *_args: (folds, None))
    monkeypatch.setattr(probability_module, "purged_mask", lambda *_args: np.ones(n, dtype=bool))
    monkeypatch.setattr(
        probability_module, "_rows",
        lambda *_args: (np.ones((100, 1)), np.tile([0.0, 1.0], 50)),
    )
    monkeypatch.setattr(
        probability_module, "_choose_method",
        lambda *_args: (_ for _ in ()).throw(AssertionError("val_tau não pode selecionar o calibrador")),
    )
    monkeypatch.setattr(
        probability_module, "_fit_pair",
        lambda *_args: (lambda x: np.full(len(x), 0.7)),
    )
    thresholds = iter((0.6, 0.8))
    monkeypatch.setattr(probability_module, "_choose_tau", lambda *_args: next(thresholds))

    trades = probability_module.oos_trades(
        times, values, values, values, close, values, "1m"
    )

    # The boundary candle is purged because its one-bar result closes at test_end.
    # The second fold threshold must not rewrite earlier OOS decisions.
    assert len(trades) == 12
    assert all(row["direction"] == "COMPRA" for row in trades)
    assert all(row["time_ms"] < 13 * 60_000 for row in trades)
    assert all(row["time_ms"] != 2 * 60_000 for row in trades)




def test_evaluate_frame_does_not_select_calibrator_on_threshold_block(monkeypatch):
    n = 240
    times = np.arange(n, dtype=np.int64) * 60_000
    values = np.ones(n)
    fold = {
        "train": (0, 1),
        "val_cal": (1, 2),
        "val_tau": (2, 3),
        "test": (3, 4),
    }
    monkeypatch.setattr(probability_module, "FEATURE_INDEX", [0])
    monkeypatch.setattr(probability_module, "HORIZON", 1)
    monkeypatch.setattr(probability_module, "causal_matrix", lambda *args, **_kwargs: np.ones((n, 1)))
    monkeypatch.setattr(probability_module, "vertical_labels", lambda *_args: np.ones(n))
    monkeypatch.setattr(probability_module, "split_bounds", lambda _times: (0, 100, 200, n))
    monkeypatch.setattr(probability_module, "make_folds", lambda *_args: ([fold], 50))
    monkeypatch.setattr(probability_module, "purged_mask", lambda *_args: np.ones(n, dtype=bool))
    monkeypatch.setattr(
        probability_module, "_rows",
        lambda *_args: (np.ones((100, 1)), np.tile([0.0, 1.0], 50)),
    )
    monkeypatch.setattr(
        probability_module, "_choose_method",
        lambda *_args: (_ for _ in ()).throw(AssertionError("val_tau não pode selecionar o calibrador")),
    )
    monkeypatch.setattr(
        probability_module, "_fit_pair",
        lambda *_args: (lambda x: np.full(len(x), 0.7)),
    )
    monkeypatch.setattr(probability_module, "_choose_tau", lambda *_args: 0.6)
    monkeypatch.setattr(probability_module, "_holdout_predictions", lambda *args, **_kwargs: (np.array([0.7]), np.array([1.0])))
    monkeypatch.setattr(probability_module, "calibrated_at", lambda *_args: 0.7)
    monkeypatch.setattr(probability_module, "_band_for", lambda *_args: {"n": 1})

    result = probability_module.evaluate_frame(
        times, values, values, values, values, values, "1m"
    )

    assert result["method"] == "platt"
    assert result["threshold"] == 0.6
    assert result["walkforward_suggestions"]["threshold_mode"] == "por_fold"


def test_walkforward_metrics_use_each_fold_threshold():
    result = suggestion_record_by_threshold(
        np.array([0.7, 0.7]),
        np.array([1.0, 1.0]),
        np.array([0.6, 0.8]),
    )
    assert result["n"] == 1
    assert result["hits"] == 1
    assert result["hit_rate"] == 1.0
    assert result["threshold"] is None
    assert result["threshold_mode"] == "por_fold"


@pytest.mark.parametrize(
    "prob,y,tau",
    [
        (np.array([0.9, 0.1]), np.array([1.0, 2.0]), 0.6),
        (np.array([np.nan, 0.1]), np.array([1.0, 0.0]), 0.6),
        (np.array([1.2, 0.1]), np.array([1.0, 0.0]), 0.6),
        (np.array([0.9, 0.1]), np.array([1.0]), 0.6),
        (np.array(["bad", "0.1"]), np.array([1.0, 0.0]), 0.6),
        (np.array([0.9, 0.1]), np.array([1.0, 0.0]), 0.5),
        (np.array([0.9, 0.1]), np.array([1.0, 0.0]), None),
    ],
)
def test_holdout_suggestion_metrics_fail_closed_on_invalid_inputs(prob, y, tau):
    result = probability_module.suggestion_record(prob, y, tau)
    assert result["n"] == 0
    assert result["hits"] == 0
    assert result["hit_rate"] is None
    assert result["threshold"] is None or result["threshold"] == tau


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


@pytest.mark.parametrize("payout", [0.0, -0.1, float("nan"), float("inf"), None, "bad"])
def test_break_even_rejects_invalid_payout(payout):
    from app.probability import break_even

    with pytest.raises(ValueError):
        break_even(payout)


@pytest.mark.parametrize(
    ("probability", "payout"),
    [
        (-0.01, 0.8),
        (1.01, 0.8),
        (float("nan"), 0.8),
        (float("inf"), 0.8),
        (0.5, 0.0),
        (0.5, float("nan")),
        (0.5, float("inf")),
        (0.5, None),
    ],
)
def test_expected_value_rejects_invalid_inputs(probability, payout):
    with pytest.raises(ValueError):
        expected_value(probability, payout)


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


def test_suggest_fails_closed_on_non_finite_probability_or_threshold():
    for probability, threshold in (
        (float("nan"), 0.55),
        (float("inf"), 0.55),
        (-0.1, 0.55),
        (1.1, 0.55),
        (0.8, float("nan")),
        (0.8, 0.49),
    ):
        result = suggest(probability, threshold, None)
        assert result["suggestion"] == "AGUARDAR"
        assert result["certified"] is False
        assert result["p_up"] == pytest.approx(0.5)
        assert result["p_down"] == pytest.approx(0.5)


def test_suggest_fails_closed_on_invalid_payout():
    for payout in (0, -0.1, float("nan"), float("inf"), "invalid"):
        result = suggest(0.9, 0.55, payout)
        assert result["suggestion"] == "AGUARDAR"
        assert result["certified"] is False
        assert result["p_up"] == pytest.approx(0.5)
        assert result["payout_profit_fraction"] is None


def test_live_calibration_minimum_history_provides_80_prior_closed_labels():
    assert MIN_LIVE_CALIBRATION_BARS == 102
    X_short, y_short = _xy(n=MIN_LIVE_CALIBRATION_BARS - 1)
    X_ready, y_ready = _xy(n=MIN_LIVE_CALIBRATION_BARS)
    short_t = len(y_short) - 1
    ready_t = len(y_ready) - 1
    short_prior = (np.arange(len(y_short)) + 1 < short_t) & np.isfinite(y_short) & np.isfinite(X_short).all(axis=1)
    ready_prior = (np.arange(len(y_ready)) + 1 < ready_t) & np.isfinite(y_ready) & np.isfinite(X_ready).all(axis=1)
    assert int(short_prior.sum()) < 80
    assert int(ready_prior.sum()) >= 80
    assert calibrated_at(X_short, y_short, short_t, "platt") == 0.5
    assert 0.0 <= calibrated_at(X_ready, y_ready, ready_t, "platt") <= 1.0



def test_empty_walkforward_metrics_keep_per_fold_threshold_schema():
    row = probability_module._empty("1m", "sem histórico suficiente")
    metrics = row["walkforward_suggestions"]
    assert metrics["n"] == 0
    assert metrics["threshold"] is None
    assert metrics["threshold_mode"] == "por_fold"



def test_holdout_predictions_stop_at_confirmation_boundary(monkeypatch):
    n = 10
    times = np.arange(n, dtype=np.int64) * DAY_MS
    X = np.arange(n, dtype=float).reshape(-1, 1)
    y = np.ones(n, dtype=float)
    masks = []

    def rows(features, labels, mask):
        masks.append(mask.copy())
        return features[mask], labels[mask]

    monkeypatch.setattr(probability_module, "_rows", rows)
    monkeypatch.setattr(
        probability_module,
        "_fit_pair",
        lambda *_args: (lambda features: features[:, 0] / 10.0),
    )

    probabilities, labels = probability_module._holdout_predictions(
        X, y, times, dev_end=6 * DAY_MS, confirm_end=9 * DAY_MS, bar=DAY_MS, method="platt"
    )

    assert np.array_equal(np.flatnonzero(masks[0]), np.array([0, 1]))
    assert np.array_equal(np.flatnonzero(masks[-1]), np.array([6]))
    assert len(probabilities) == len(labels) == 1


def test_suggest_rejects_neutral_threshold_at_half():
    result = suggest(0.99, 0.5, None)
    assert result["suggestion"] == "AGUARDAR"
    assert result["certified"] is False
    assert result["p_up"] == pytest.approx(0.5)
    assert result["p_down"] == pytest.approx(0.5)


def test_oos_threshold_metrics_reject_neutral_threshold():
    result = suggestion_record_by_threshold(
        np.array([0.99, 0.01, 0.99]),
        np.array([1.0, 0.0, 1.0]),
        np.array([0.5, 0.5, 0.6]),
    )
    assert result["n"] == 1
    assert result["hits"] == 1


def test_oos_threshold_metrics_reject_non_binary_labels():
    result = suggestion_record_by_threshold(
        np.array([0.99, 0.99, 0.01]),
        np.array([1.0, 2.0, -1.0]),
        np.array([0.6, 0.6, 0.6]),
    )
    assert result["n"] == 1
    assert result["hits"] == 1


@pytest.mark.parametrize(
    "prob,y",
    [
        (np.array([0.99, 0.01]), np.array([1.0])),
        (np.array([np.nan, 0.01]), np.array([1.0, 0.0])),
        (np.array([1.2, 0.01]), np.array([1.0, 0.0])),
        (np.array([0.99, 0.01]), np.array([1.0, 2.0])),
        (np.array(["bad", "0.1"]), np.array([1.0, 0.0])),
    ],
)
def test_threshold_selection_ignores_invalid_inputs(prob, y):
    assert probability_module._choose_tau(prob, y) == probability_module.FALLBACK_TAU


@pytest.mark.parametrize(
    "probability,threshold",
    [(0.99, 0.5), (0.01, 0.5), (float("nan"), 0.6), (1.1, 0.6), (None, 0.6), ("inválido", 0.6), (0.7, None), (0.7, "inválido")],
)
def test_acted_side_fails_closed_on_invalid_or_neutral_inputs(probability, threshold):
    assert probability_module._acted_side(probability, threshold) == "AGUARDAR"


def test_design_rejects_non_binary_labels_before_training():
    X = np.ones((5, 2), dtype=float)
    y = np.array([0.0, 1.0, 2.0, -1.0, np.nan])
    mask = probability_module._design(X, y)
    assert mask.tolist() == [True, True, False, False, False]


def test_design_rejects_misaligned_feature_and_label_shapes():
    with pytest.raises(ValueError, match="dimensões alinhadas"):
        probability_module._design(np.ones((3, 2)), np.ones(2))


@pytest.mark.parametrize(
    "x_train,y_train,x_cal,y_cal",
    [
        (np.ones((40, 2)), np.ones(39), np.ones((20, 2)), np.tile([0.0, 1.0], 10)),
        (np.ones((40, 2)), np.tile([0.0, 1.0], 20), np.ones((20, 3)), np.tile([0.0, 1.0], 10)),
        (np.ones((40, 2)), np.full(40, 2.0), np.ones((20, 2)), np.tile([0.0, 1.0], 10)),
        (np.ones((40, 0)), np.tile([0.0, 1.0], 20), np.ones((20, 0)), np.tile([0.0, 1.0], 10)),
    ],
)
def test_fit_pair_rejects_malformed_or_invalid_training_data(x_train, y_train, x_cal, y_cal):
    assert probability_module._fit_pair(x_train, y_train, x_cal, y_cal, "platt") is None


def test_fit_pair_filters_invalid_rows_before_training():
    rng = np.random.default_rng(17)
    x_train = rng.normal(size=(100, 2))
    y_train = np.tile([0.0, 1.0], 50)
    x_train[0, 0] = np.nan
    y_train[1] = 2.0
    x_cal = rng.normal(size=(40, 2))
    y_cal = np.tile([0.0, 1.0], 20)
    x_cal[0, 0] = np.inf
    y_cal[1] = -1.0

    apply = probability_module._fit_pair(x_train, y_train, x_cal, y_cal, "platt")

    assert apply is not None
    predictions = apply(np.ones((3, 2)))
    assert predictions.shape == (3,)
    assert np.isfinite(predictions).all()
    assert ((predictions >= 0.0) & (predictions <= 1.0)).all()

@pytest.mark.parametrize(
    "prob,y",
    [
        (np.array([0.2, 0.8]), np.array([0.0])),
        (np.array(["bad", "0.8"]), np.array([0.0, 1.0])),
        (np.array([np.nan, 0.8]), np.array([0.0, 1.0])),
        (np.array([1.2, 0.8]), np.array([0.0, 1.0])),
        (np.array([0.2, 0.8]), np.array([0.0, 2.0])),
    ],
)
def test_brier_score_rejects_malformed_or_invalid_probability_rows(prob, y):
    assert probability_module.brier_score(prob, y) is None


def test_brier_score_uses_only_valid_binary_probability_rows():
    result = probability_module.brier_score(
        np.array([0.2, 0.9]),
        np.array([0.0, 1.0]),
    )
    assert result == pytest.approx(0.025)


@pytest.mark.parametrize(
    "prob,y",
    [
        (np.array([0.2, 0.8]), np.array([0.0])),
        (np.array(["bad", "0.8"]), np.array([0.0, 1.0])),
        (np.array([0.2, 0.8]), np.array([0.0, 2.0])),
    ],
)
def test_reliability_rejects_malformed_or_invalid_probability_rows(prob, y):
    assert probability_module.reliability(prob, y) == []


def test_reliability_excludes_invalid_rows_from_bins():
    rows = probability_module.reliability(
        np.array([0.2, 0.8, np.nan, 1.2]),
        np.array([0.0, 1.0, 1.0, 0.0]),
    )
    assert sum(row["n"] for row in rows) == 2
    assert sum(row["hits"] for row in rows) == 1

def test_walkforward_metrics_fail_closed_on_unconvertible_arrays():
    result = suggestion_record_by_threshold(
        np.array(["inválido"]),
        np.array([1.0]),
        np.array([0.6]),
    )
    assert result["n"] == 0
    assert result["hits"] == 0
    assert result["hit_rate"] is None
    assert result["threshold_mode"] == "por_fold"


def test_walkforward_metrics_reject_non_vector_inputs():
    with pytest.raises(ValueError, match="vetores"):
        suggestion_record_by_threshold(
            np.ones((2, 1)),
            np.ones((2, 1)),
            np.full((2, 1), 0.6),
        )

def test_fit_pair_returns_none_when_base_model_fit_fails(monkeypatch):
    from sklearn import linear_model

    class BrokenLogisticRegression:
        def __init__(self, **_kwargs):
            pass

        def fit(self, *_args, **_kwargs):
            raise ValueError("fit inválido")

    monkeypatch.setattr(linear_model, "LogisticRegression", BrokenLogisticRegression)
    x_train = np.arange(100, dtype=float).reshape(50, 2)
    y_train = np.array([0, 1] * 25, dtype=float)
    x_cal = np.empty((0, 2), dtype=float)
    y_cal = np.empty((0,), dtype=float)
    assert probability_module._fit_pair(
        x_train, y_train, x_cal, y_cal, "platt"
    ) is None


def test_fit_pair_raw_fallback_handles_malformed_prediction_input():
    x_train = np.arange(100, dtype=float).reshape(50, 2) / 100.0
    y_train = np.array([0, 1] * 25, dtype=float)
    x_cal = np.empty((0, 2), dtype=float)
    y_cal = np.empty((0,), dtype=float)
    apply = probability_module._fit_pair(
        x_train, y_train, x_cal, y_cal, "platt"
    )
    assert apply is not None
    assert np.all(apply(np.array([[np.nan, 1.0]])) == 0.5)
    assert np.all(apply(np.ones((2, 3))) == 0.5)
