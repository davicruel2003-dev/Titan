"""Regressions for timeframe-specific research-window geometry."""

from app.protocol import DAY_MS, PROTOCOL, window_days
from app.walkforward import make_folds


def test_only_one_hour_uses_two_day_tau_and_test_windows():
    for interval in ("1m", "5m", "15m", "30m"):
        assert window_days(interval, "val_tau_days") == 1
        assert window_days(interval, "test_days") == 1
    assert window_days("1h", "val_tau_days") == 2
    assert window_days("1h", "test_days") == 2
    assert PROTOCOL["min_signals_fold"] == 15
    assert PROTOCOL["max_coverage"] == 0.40


def test_hourly_fold_geometry_makes_existing_constraints_feasible():
    t0 = 0
    dev_end = 30 * DAY_MS
    hourly, _ = make_folds(t0, dev_end, "1h")
    five_min, _ = make_folds(t0, dev_end, "5m")

    assert hourly
    assert all(f["val_tau"][1] - f["val_tau"][0] == 2 * DAY_MS for f in hourly)
    assert all(f["test"][1] - f["test"][0] == 2 * DAY_MS for f in hourly)
    assert all(f["val_tau"][1] - f["val_tau"][0] == DAY_MS for f in five_min)
    assert all(f["test"][1] - f["test"][0] == DAY_MS for f in five_min)

    # Dois dias geram 48 candles horários; após purga de até 5 barras,
    # há ao menos 43 oportunidades. Quinze sinais ocupam <= 40%.
    opportunities_after_max_purge = 2 * 24 - 5
    assert opportunities_after_max_purge >= 15
    assert 15 / opportunities_after_max_purge <= PROTOCOL["max_coverage"]


def test_hourly_freeze_tau_window_uses_same_two_day_override():
    assert window_days("1h", "val_tau_days") * DAY_MS == 2 * DAY_MS
    assert window_days("30m", "val_tau_days") * DAY_MS == DAY_MS
