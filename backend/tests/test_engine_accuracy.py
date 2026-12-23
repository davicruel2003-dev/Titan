import numpy as np

from app.engine import decide


def _votes(directions, probabilities):
    names = ("tendencia", "candle", "momentum", "volatilidade", "suporte_resistencia", "pullback")
    return {
        name: (np.full(40, float(direction)), np.full(40, float(probability)))
        for name, direction, probability in zip(names, directions, probabilities)
    }


def test_unlocked_paper_requires_three_voters_and_67_percent_consensus(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 0, 0, 0, 0], [0.70, 0.70, 0.5, 0.5, 0.5, 0.5]),
    )
    result = decide("BTCUSDT.OTC", np.ones(40), np.ones(40), np.ones(40), np.ones(40),
                    {"approved": False}, 1.0, allow_unlocked_paper=True)
    assert result["signal"] == "AGUARDAR"


def test_unlocked_paper_accepts_consistent_three_voter_quorum(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 1, -1, 0, 0], [0.70, 0.70, 0.70, 0.30, 0.5, 0.5]),
    )
    result = decide("BTCUSDT.OTC", np.ones(40), np.ones(40), np.ones(40), np.ones(40),
                    {"approved": False}, 1.0, allow_unlocked_paper=True)
    assert result["signal"] == "COMPRA"
    assert result["consensus"] >= 0.67


def test_unlocked_paper_blocks_low_quality_data(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 1, -1, 0, 0], [0.70, 0.70, 0.70, 0.30, 0.5, 0.5]),
    )
    result = decide("BTCUSDT.OTC", np.ones(40), np.ones(40), np.ones(40), np.ones(40),
                    {"approved": False}, 0.69, allow_unlocked_paper=True)
    assert result["signal"] == "AGUARDAR"



def test_meta_label_model_uses_supported_sklearn_regularization(monkeypatch):
    from app import meta_labeling

    meta_labeling._META_MODEL_CACHE.clear()
    rng = np.random.default_rng(107)
    features = rng.normal(size=(120, 10))
    labels = np.resize(np.array([0, 1], dtype=np.int64), 120)
    scaler, classifier = meta_labeling._fit_cached_meta_model(features, labels)
    probabilities = classifier.predict_proba(scaler.transform(features[:12]))[:, 1]
    assert probabilities.shape == (12,)
    assert np.isfinite(probabilities).all()
    assert ((probabilities >= 0.0) & (probabilities <= 1.0)).all()



def test_volatility_is_a_filter_not_a_duplicate_directional_vote(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 1, 0, 0, 0], [0.70, 0.70, 0.70, 0.5, 0.5, 0.5]),
    )
    result = decide(
        "BTCUSDT.OTC",
        np.ones(40), np.ones(40), np.ones(40), np.ones(40),
        {"approved": False}, 1.0, allow_unlocked_paper=True,
    )
    volatility = next(v for v in result["votes"] if v["member"] == "volatilidade")
    assert result["signal"] == "AGUARDAR"
    assert "volatilidade acima do limite" in result["justification"]
    assert volatility["direction"] == "ABSTÉM"
    assert volatility["weight"] == 0.0
    assert "não conta como voto independente" in volatility["rationale"]


def test_gbm_holdout_training_purges_labels_crossing_dev_boundary(monkeypatch):
    from research import run_study

    n = 200
    bar_ms = 5 * 60_000
    horizon = 3
    times = np.arange(n, dtype=np.int64) * bar_ms
    dev_end = 150 * bar_ms
    captured = {}

    monkeypatch.setattr(
        run_study,
        "split_bounds",
        lambda _times: (0, dev_end, 175 * bar_ms, int(times[-1])),
    )
    monkeypatch.setattr("app.walkforward.make_folds", lambda *_: ([], 0))

    def capture_winsorize_fit(x, mask):
        captured["prefix_mask"] = mask.copy()
        return np.zeros(x.shape[1]), np.ones(x.shape[1])

    monkeypatch.setattr(run_study, "winsorize_fit", capture_winsorize_fit)
    monkeypatch.setattr(run_study, "winsorize_apply", lambda x, _lo, _hi: x)
    monkeypatch.setattr(run_study, "fit_gbm", lambda x, y: object())
    monkeypatch.setattr(run_study, "predict_gbm", lambda _model, x: np.full(len(x), 0.6))

    x = np.ones((n, 2), dtype=float)
    y = np.resize(np.array([0.0, 1.0]), n)
    dirs = np.zeros((1, n))
    probs = np.full((1, n), 0.5)
    run_study._gbm_fill(dirs, probs, ["ml_gbm"], x, y, times, "5m", horizon, 0)

    mask = captured["prefix_mask"]
    assert mask.any()
    assert np.all(times[mask] + horizon * bar_ms < dev_end)


def test_invalid_data_quality_always_blocks_signal(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 1, 0, 0, 0], [0.70, 0.70, 0.70, 0.5, 0.5, 0.5]),
    )
    for quality in (float("nan"), float("inf"), -0.01, 1.01):
        result = decide(
            "BTCUSDT.OTC",
            np.ones(40), np.ones(40), np.ones(40), np.ones(40),
            {"approved": True, "weights": {
                "tendencia": 1.0, "candle": 1.0, "momentum": 1.0,
                "suporte_resistencia": 1.0, "pullback": 1.0,
            }, "tau": 0.05},
            quality,
        )
        assert result["signal"] == "AGUARDAR"
        assert result["data_quality"] == 0.0
        assert "qualidade dos dados inválida" in result["justification"]



def test_malformed_ohlc_always_blocks_before_voting(monkeypatch):
    def unexpected_vote(*_):
        raise AssertionError("voting must not run for invalid OHLC")

    monkeypatch.setattr("app.engine.classical_votes", unexpected_vote)
    base = np.linspace(100.0, 101.0, 40)
    cases = [
        (base, base, base, base[:-1]),
        (base, np.full(40, np.nan), base, base),
        (base, base, base, np.full(40, np.inf)),
        (base, base, base, np.full(40, -1.0)),
        (base, base - 1.0, base, base),
        (base, base, base + 1.0, base),
    ]
    for open_, high, low, close in cases:
        result = decide("BTCUSDT.OTC", open_, high, low, close, {"approved": True}, 1.0)
        assert result["signal"] == "AGUARDAR"
        assert result["confidence"] == 0.0


def test_valid_flat_ohlc_is_not_rejected(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([0, 0, 0, 0, 0, 0], [0.5] * 6),
    )
    flat = np.full(40, 100.0)
    result = decide("BTCUSDT.OTC", flat, flat, flat, flat, {"approved": False}, 1.0)
    assert result["signal"] == "AGUARDAR"
    assert "OHLC" not in result["justification"]



def test_committee_treats_invalid_model_outputs_as_abstentions():
    from app.committee import chair_arrays

    dirs = np.array([[1.0], [1.0], [1.0], [1.0]])
    probs = np.array([[0.70], [np.nan], [1.20], [0.80]])
    weights = np.array([1.0, 1.0, 1.0, np.inf])
    result = chair_arrays(dirs, probs, weights, tau=0.05, quorum=0.5, min_voters=1)
    assert result["voters"][0] == 1
    assert result["signal"][0] == "COMPRA"
    assert result["p_up"][0] == 0.70


def test_committee_rejects_inconsistent_array_shapes():
    import pytest
    from app.committee import chair_arrays

    with pytest.raises(ValueError, match="inconsistent shapes"):
        chair_arrays(np.ones((2, 3)), np.ones((1, 3)), np.ones(2), tau=0.05)



def test_committee_calibration_ignores_non_binary_outcome_labels():
    import numpy as np
    from app.committee import score_signals, weights_from_hits

    dirs = np.array([
        [1.0, 1.0, 1.0, 1.0],
        [-1.0, -1.0, -1.0, -1.0],
    ])
    y = np.array([1.0, 0.0, 2.0, np.nan])
    mask = np.array([True, True, True, True])

    weights = weights_from_hits(dirs, y, mask, min_n=2)
    assert weights[0] == 0.0
    assert weights[1] == 0.0

    scored = score_signals(
        np.array(["COMPRA", "VENDA", "COMPRA", "VENDA"], dtype=object),
        y,
        mask,
    )
    assert scored["n"] == 2
    assert scored["opportunities"] == 2
    assert scored["hits"] == 2
    assert scored["losses"] == 0
    assert scored["coverage"] == 1.0


def test_committee_calibration_keeps_valid_binary_labels():
    import numpy as np
    from app.committee import score_signals, weights_from_hits

    dirs = np.array([[1.0, -1.0, 1.0, -1.0]])
    y = np.array([1.0, 0.0, 1.0, 0.0])
    mask = np.ones(4, dtype=bool)

    weights = weights_from_hits(dirs, y, mask, min_n=4)
    assert weights.tolist() == [0.5]

    scored = score_signals(
        np.array(["COMPRA", "VENDA", "COMPRA", "VENDA"], dtype=object),
        y,
        mask,
    )
    assert scored["n"] == 4
    assert scored["hits"] == 4
    assert scored["losses"] == 0



def test_committee_rejects_invalid_threshold_configuration():
    import numpy as np
    import pytest
    from app.committee import chair_arrays

    dirs = np.ones((3, 2))
    probs = np.full((3, 2), 0.7)
    weights = np.ones(3)
    for tau in (float("nan"), float("inf"), -0.01, 1.0001):
        with pytest.raises(ValueError, match="tau"):
            chair_arrays(dirs, probs, weights, tau=tau)
    for quorum in (float("nan"), float("inf"), 0.0, -0.1, 1.01):
        with pytest.raises(ValueError, match="quorum"):
            chair_arrays(dirs, probs, weights, tau=0.05, quorum=quorum)
    for min_voters in (0, -1, 4, 1.5, True):
        with pytest.raises(ValueError, match="min_voters"):
            chair_arrays(dirs, probs, weights, tau=0.05, min_voters=min_voters)


def test_committee_rejects_malformed_calibration_shapes_and_minimum():
    import numpy as np
    import pytest
    from app.committee import score_signals, weights_from_hits

    with pytest.raises(ValueError, match="inconsistent shapes"):
        weights_from_hits(np.ones((2, 3)), np.ones(2), np.ones(2, dtype=bool))
    with pytest.raises(ValueError, match="positive integer"):
        weights_from_hits(np.ones((1, 2)), np.ones(2), np.ones(2, dtype=bool), min_n=0)
    with pytest.raises(ValueError, match="inconsistent shapes"):
        score_signals(np.array(["COMPRA"]), np.ones(2), np.ones(2, dtype=bool))



def test_engine_fails_closed_on_invalid_champion_tau(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 1, 0, 0, 0], [0.70, 0.70, 0.70, 0.5, 0.5, 0.5]),
    )
    for tau in (float("nan"), float("inf"), -0.01, 1.0001, "invalid"):
        result = decide(
            "BTCUSDT.OTC",
            np.ones(40), np.ones(40), np.ones(40), np.ones(40),
            {"approved": True, "weights": {
                "tendencia": 1.0, "candle": 1.0, "momentum": 1.0,
                "suporte_resistencia": 1.0, "pullback": 1.0,
            }, "tau": tau},
            1.0,
        )
        assert result["signal"] == "AGUARDAR"
        assert "limiar de confiança" in result["justification"]



def test_engine_fails_closed_on_malformed_weight_configuration(monkeypatch):
    import pytest

    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 1, 1, 0, 0], [0.70, 0.70, 0.70, 0.70, 0.5, 0.5]),
    )
    base = {
        "approved": True,
        "weights": {
            "tendencia": 1.0, "candle": 1.0, "momentum": 1.0,
            "suporte_resistencia": 1.0, "pullback": 1.0,
        },
        "tau": 0.05,
    }
    invalid_maps = [
        None,
        [],
        {"tendencia": "not-a-number"},
        {"tendencia": float("nan")},
        {"tendencia": float("inf")},
        {"tendencia": -0.1},
        {"tendencia": True},
    ]
    for weights in invalid_maps:
        spec = {**base, "weights": weights}
        result = decide(
            "BTCUSDT.OTC", np.ones(40), np.ones(40), np.ones(40), np.ones(40),
            spec, 1.0,
        )
        assert result["signal"] == "AGUARDAR"
        assert result["confidence"] == 0.0
        assert "peso" in result["justification"] or "mapa de pesos" in result["justification"]

    result = decide(
        "BTCUSDT.OTC", np.ones(40), np.ones(40), np.ones(40), np.ones(40),
        ["not", "a", "spec"], 1.0,
    )
    assert result["signal"] == "AGUARDAR"
    assert "configuração do ativo inválida" in result["justification"]


def test_engine_accepts_zero_and_positive_finite_weights(monkeypatch):
    monkeypatch.setattr(
        "app.engine.classical_votes",
        lambda *_: _votes([1, 1, 1, 0, 0, 0], [0.70, 0.70, 0.70, 0.5, 0.5, 0.5]),
    )
    result = decide(
        "BTCUSDT.OTC", np.ones(40), np.ones(40), np.ones(40), np.ones(40),
        {"approved": True, "weights": {
            "tendencia": 1.0, "candle": 1.0, "momentum": 1.0,
            "suporte_resistencia": 0.0, "pullback": 0.0,
        }, "tau": 0.05},
        1.0,
    )
    assert result["signal"] in ("COMPRA", "AGUARDAR")
