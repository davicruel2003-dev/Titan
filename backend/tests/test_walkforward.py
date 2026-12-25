import numpy as np

from app.protocol import DAY_MS, PROTOCOL
from app.walkforward import make_folds, purged_mask


def test_purged_mask_excludes_labels_touching_next_block_boundary():
    times = np.array([0, 1, 2, 3, 4, 5], dtype=np.int64)
    # Horizon 2: only labels ending strictly before label_before=5 are allowed.
    mask = purged_mask(times, 0, 6, horizon=2, bar_ms=1, label_before=5)
    assert mask.tolist() == [True, True, False, False, False, False]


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
        minimum_train_start = search_end - int(PROTOCOL["train_days"]) * DAY_MS
        assert train_start >= minimum_train_start
    for previous, current in zip(folds, folds[1:]):
        assert current["test"][0] > previous["test"][0]
        assert current["train"][0] > previous["train"][0]


def test_make_folds_omits_incomplete_final_test_window():
    # A development window too short for a complete train/calibration/threshold/test
    # sequence must not produce a partial test fold.
    folds, _ = make_folds(0, 5 * DAY_MS, "1m")
    assert folds == []



def test_freeze_on_prefix_uses_only_pre_end_purged_validation(monkeypatch):
    import app.walkforward as walkforward

    seen = {}

    def fake_weights(dirs, labels, mask):
        seen["cal"] = mask.copy()
        return np.ones(dirs.shape[1], dtype=float)

    def fake_tau(dirs, probs, weights, labels, mask, *_args, **_kwargs):
        seen["tau"] = mask.copy()
        return 0.6

    monkeypatch.setattr(walkforward, "weights_from_hits", fake_weights)
    monkeypatch.setattr(walkforward, "choose_tau", fake_tau)

    times = np.array(
        [0, DAY_MS, 2 * DAY_MS, 3 * DAY_MS - 60_000, 3 * DAY_MS, 4 * DAY_MS],
        dtype=np.int64,
    )
    dirs = np.zeros((len(times), 3), dtype=float)
    probs = np.full_like(dirs, 0.5)
    labels = np.ones(len(times), dtype=float)

    frozen = walkforward.freeze_on_prefix(
        dirs, probs, labels, times, end_ms=3 * DAY_MS, interval="1m", horizon=1
    )

    assert frozen["tau"] == 0.6
    assert np.flatnonzero(seen["cal"]).tolist() == [1]
    # A label ending exactly at end_ms is purged; no confirm/promotion row is used.
    assert np.flatnonzero(seen["tau"]).tolist() == [2]

 
 
def test_apply_frozen_purges_labels_reaching_past_evaluation_end(monkeypatch):
    import app.walkforward as walkforward

    seen = {}

    def fake_chair(*_args, **_kwargs):
        return {"signal": np.array(["COMPRA"] * 5)}

    def fake_score(_signals, _labels, mask):
        seen["mask"] = mask.copy()
        return {"n": int(mask.sum())}

    monkeypatch.setattr(walkforward, "chair_arrays", fake_chair)
    monkeypatch.setattr(walkforward, "score_signals", fake_score)

    times = np.array([0, 60_000, 120_000, 180_000, 240_000], dtype=np.int64)
    labels = np.ones(5, dtype=float)
    frozen = {
        "weights": np.ones(3, dtype=float),
        "tau": 0.6,
        "interval": "1m",
        "horizon": 2,
    }

    result = walkforward.apply_frozen(
        np.zeros((5, 3)), np.full((5, 3), 0.5), labels, times,
        start_ms=0, end_ms=180_000, frozen=frozen, names=["A", "B", "C"],
    )

    # The first label closes exactly at 3m (the boundary); none is mature
    # strictly before the end of this short evaluation window.
    assert np.flatnonzero(seen["mask"]).tolist() == []
    assert result["score"]["n"] == 0
    assert len(result["signals"]) == 0


def test_walk_forward_purges_test_labels_crossing_fold_end(monkeypatch):
    import app.walkforward as walkforward

    seen = {}
    fold = {
        "train": (0, DAY_MS),
        "val_cal": (DAY_MS, 2 * DAY_MS),
        "val_tau": (2 * DAY_MS, 3 * DAY_MS),
        "test": (3 * DAY_MS, 6 * DAY_MS),
    }
    monkeypatch.setattr(walkforward, "split_bounds", lambda _times: (0, 10 * DAY_MS, 12 * DAY_MS, 15 * DAY_MS))
    monkeypatch.setattr(walkforward, "make_folds", lambda *_args: ([fold], 0))
    monkeypatch.setattr(walkforward, "weights_from_hits", lambda dirs, labels, mask: np.ones(dirs.shape[1]))
    monkeypatch.setattr(walkforward, "choose_tau", lambda *_args, **_kwargs: 0.6)
    monkeypatch.setattr(
        walkforward, "chair_arrays",
        lambda dirs, probs, weights, tau, quorum, min_voters: {"signal": np.array(["COMPRA"] * len(dirs))},
    )

    def fake_score(signals, labels, mask):
        seen["mask"] = mask.copy()
        return {"n": int(mask.sum()), "hits": int(mask.sum()), "wilson_lb": 0.5, "coverage": 0.1}

    monkeypatch.setattr(walkforward, "score_signals", fake_score)

    times = np.array(
        [3 * DAY_MS, 4 * DAY_MS, 6 * DAY_MS - 120_000, 6 * DAY_MS],
        dtype=np.int64,
    )
    dirs = np.zeros((4, 3), dtype=float)
    probs = np.full_like(dirs, 0.5)
    labels = np.ones(4, dtype=float)

    walkforward.walk_forward(dirs, probs, labels, times, "1m", horizon=1)

    # The candle at 6d-2m closes its one-bar horizon exactly at the fold end and is excluded.
    assert np.flatnonzero(seen["mask"]).tolist() == [0, 1]
