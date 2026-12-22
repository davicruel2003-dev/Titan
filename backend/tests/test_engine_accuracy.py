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
