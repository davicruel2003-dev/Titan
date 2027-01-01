"""Regression tests for the offline research model runners."""

import numpy as np

from research.run_limit import _fit_model


def test_logistic_candidate_fits_and_returns_finite_probabilities() -> None:
    rng = np.random.default_rng(20261227)
    x_train = rng.normal(size=(240, 6))
    logits = 0.7 * x_train[:, 0] - 0.35 * x_train[:, 1]
    y_train = (logits + rng.normal(scale=0.8, size=len(logits)) > 0).astype(int)
    x_test = rng.normal(size=(32, 6))

    probabilities = _fit_model("logistic", x_train, y_train, x_test)

    assert probabilities.shape == (len(x_test),)
    assert np.isfinite(probabilities).all()
    assert ((probabilities >= 0.0) & (probabilities <= 1.0)).all()


def test_logistic_candidate_abstains_on_insufficient_training_rows() -> None:
    probabilities = _fit_model(
        "logistic",
        np.zeros((20, 3)),
        np.array([0, 1] * 10),
        np.zeros((5, 3)),
    )
    assert np.isnan(probabilities).all()
