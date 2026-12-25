import numpy as np

from app.protocol import DAY_MS, PROTOCOL
from app.walkforward import make_folds, purged_mask


def test_purged_mask_excludes_labels_touching_next_block_boundary():
    times = np.array([0, 1, 2, 3, 4, 5], dtype=np.int64)
    # Horizon 2: only labels ending strictly before label_before=5 are allowed.
    mask = purged_mask(times, 0, 6, horizon=2, bar_ms=1, label_before=5)
    assert mask.tolist() == [True, True, True, False, False, False]


def test_purged_mask_respects_half_open_source_interval():
    times = np.array([9, 10, 11, 19, 20], dtype=np.int64)
    mask = purged_mask(times, 10, 20, horizon=1, bar_ms=1, label_before=None)
    assert mask.tolist() == [False, True, True, True, False]


def test_make_folds_are_ordered_disjoint_and_inside_development_window():
    t0 = 0
    dev_end = 30 * DAY_MS
    folds, search_end = make_folds(t0, dev_end, "1m")
    assert folds
    assert search_end > t0
    for fold in folds:
        train_start, train_end = fold["train"]
        cal_start, cal_end = fold["val_cal"]
        tau_start, tau_end = fold["val_tau"]
        test_start, test_end = fold["test"]
        assert t0 <= train_start < train_end == cal_start
        assert cal_start < cal_end == tau_start
        assert tau_start < tau_end == test_start
        assert test_start < test_end <= dev_end
        minimum_train_start = search_end - int(PROTOCOL["train_days"]) * DAY_MS\n        assert train_start >= minimum_train_start
    for previous, current in zip(folds, folds[1:]):
        assert current["test"][0] > previous["test"][0]
        assert current["train"][0] > previous["train"][0]


def test_make_folds_omits_incomplete_final_test_window():
    # A development window too short for a complete train/calibration/threshold/test
    # sequence must not produce a partial test fold.
    folds, _ = make_folds(0, 5 * DAY_MS, "1m")
    assert folds == []
