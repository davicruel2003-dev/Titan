import numpy as np

from app.limit_stats import (
    fano_accuracy_ceiling,
    holm_reject,
    ljung_box,
    pbo_cscv,
    runs_test,
    variance_ratio,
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


def test_white_noise_is_not_a_strong_signal():
    rng = np.random.default_rng(1)
    x = rng.normal(size=2000)
    box = ljung_box(x, 10)
    assert box["pvalue"] is not None
    assert box["pvalue"] > 0.001
    signs = np.sign(x)
    runs = runs_test(signs)
    assert runs["pvalue"] > 0.001
    vr = variance_ratio(x, 4)
    assert abs(vr["vr"] - 1) < 0.25


def test_fano_ceiling_of_a_coin_is_near_one_half():
    assert abs(fano_accuracy_ceiling(1.0) - 0.5) < 0.02
    assert abs(fano_accuracy_ceiling(0.0) - 1.0) < 0.02


def test_holm_and_pbo_noise():
    assert holm_reject([0.001, 0.04, 0.2], 0.05) == [True, False, False]
    rng = np.random.default_rng(2)
    scores = rng.normal(size=(8, 12))
    first = pbo_cscv(scores)
    second = pbo_cscv(scores)
    assert first["pbo"] == second["pbo"]
    assert 0.0 <= first["pbo"] <= 1.0


def test_safety_still_locked():
    assert PAPER_ONLY == "ACTIVE"
    assert XGLOBAL_ONLY == "ACTIVE"
    assert SHADOW_ONLY is True
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert EXTERNAL_FALLBACKS_DISABLED is True
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert KELLY == "LOCKED_PENDING_80PCT_CERTIFICATION"


def test_holdout_cut_is_the_last_fifth():
    n = 1000
    cut = int(n * 0.80)
    assert cut == 800
    dev = np.arange(cut)
    hold = np.arange(cut, n)
    assert dev.max() < hold.min()
    assert len(hold) / n == 0.2
