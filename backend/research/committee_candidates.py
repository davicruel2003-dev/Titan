"""Research-only candidate voters. Never wired into the operational signal path."""

from __future__ import annotations

import numpy as np


RSI_CANDIDATES = (
    {"name": "rsi_reversal_45_55", "lower": 45.0, "upper": 55.0},
    {"name": "rsi_reversal_40_60", "lower": 40.0, "upper": 60.0},
    {"name": "rsi_reversal_35_65", "lower": 35.0, "upper": 65.0},
)


def rsi_reversal_votes(rsi: np.ndarray, lower: float, upper: float) -> tuple[np.ndarray, np.ndarray]:
    """Contrarian RSI vote; neutral in the middle and on invalid inputs."""
    values = np.asarray(rsi, dtype=float)
    if values.ndim != 1:
        raise ValueError("RSI must be one-dimensional")
    if not (0.0 < lower < 50.0 < upper < 100.0):
        raise ValueError("RSI thresholds must straddle 50 inside (0, 100)")
    if lower >= upper:
        raise ValueError("lower threshold must be below upper threshold")
    direction = np.zeros(len(values), dtype=float)
    valid = np.isfinite(values) & (values >= 0.0) & (values <= 100.0)
    direction[valid & (values <= lower)] = 1.0
    direction[valid & (values >= upper)] = -1.0
    strength = np.zeros(len(values), dtype=float)
    strength[direction > 0] = (lower - values[direction > 0]) / 50.0
    strength[direction < 0] = (values[direction < 0] - upper) / 50.0
    magnitude = np.minimum(np.tanh(np.maximum(strength, 0.0)), 0.5)
    probability = np.full(len(values), 0.5, dtype=float)
    probability[direction > 0] += magnitude[direction > 0]
    probability[direction < 0] -= magnitude[direction < 0]
    return direction, probability
