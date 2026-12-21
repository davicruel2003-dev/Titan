import numpy as np
import pytest

from app.meta_labeling import _META_MODEL_CACHE, _fit_cached_meta_model


def test_meta_labeling_fits_sklearn_logistic_regression_with_valid_c_parameter():
    _META_MODEL_CACHE.clear()
    X = np.asarray(
        [
            [-2.0, -1.0, 0.2],
            [-1.8, -0.8, 0.1],
            [-1.5, -1.2, 0.3],
            [-1.2, -0.7, 0.0],
            [-0.9, -1.1, 0.2],
            [-0.5, -0.4, 0.1],
            [0.5, 0.4, -0.1],
            [0.9, 0.8, -0.2],
            [1.2, 0.7, -0.1],
            [1.5, 1.2, -0.3],
            [1.8, 0.8, -0.2],
            [2.0, 1.1, -0.1],
        ],
        dtype=np.float64,
    )
    y = np.asarray([0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1], dtype=np.int64)

    scaler, model = _fit_cached_meta_model(X, y)

    assert model.get_params()["C"] == pytest.approx(0.2)
    probabilities = model.predict_proba(scaler.transform(X))
    assert probabilities.shape == (len(X), 2)
    assert np.isfinite(probabilities).all()
    assert np.allclose(probabilities.sum(axis=1), 1.0)

    cached_scaler, cached_model = _fit_cached_meta_model(X.copy(), y.copy())
    assert cached_scaler is scaler
    assert cached_model is model
