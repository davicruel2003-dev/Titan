"""Walk-forward com purga do horizonte. O holdout confirmatório não escolhe o modelo."""

from __future__ import annotations

import numpy as np

from .committee import chair_arrays, choose_tau, score_signals, weights_from_hits
from .protocol import DAY_MS, INTERVAL_MS, PROTOCOL


def split_bounds(times: np.ndarray) -> tuple[int, int, int, int]:
    t0 = int(times[0])
    t1 = int(times[-1])
    span = max(t1 - t0, 1)
    dev_end = t0 + int(PROTOCOL["dev_fraction"] * span)
    confirm_end = t0 + int((PROTOCOL["dev_fraction"] + PROTOCOL["confirm_fraction"]) * span)
    return t0, dev_end, confirm_end, t1


def make_folds(t0: int, dev_end: int, interval: str) -> tuple[list[dict], int]:
    search_end = t0 + int(PROTOCOL["search_fraction_of_dev"] * (dev_end - t0))
    train = int(PROTOCOL["train_days"]) * DAY_MS
    val_cal = int(PROTOCOL["val_cal_days"]) * DAY_MS
    val_tau = int(PROTOCOL["val_tau_days"]) * DAY_MS
    test = int(PROTOCOL["test_days"]) * DAY_MS
    step = int(PROTOCOL["step_days"]) * DAY_MS
    cursor = search_end + val_cal + val_tau
    folds = []
    while cursor + test <= dev_end and cursor - val_tau - val_cal - train >= t0:
        folds.append(
            {
                "train": (cursor - val_tau - val_cal - train, cursor - val_tau - val_cal),
                "val_cal": (cursor - val_tau - val_cal, cursor - val_tau),
                "val_tau": (cursor - val_tau, cursor),
                "test": (cursor, cursor + test),
            }
        )
        cursor += step
    return folds, search_end


def purged_mask(times: np.ndarray, start: int, end: int, horizon: int, bar_ms: int, label_before: int | None) -> np.ndarray:
    """Inclui apenas rótulos cujo candle de vencimento já fechou antes do limite.

    ``times`` marca a abertura do candle de entrada; ``vertical_labels`` compara
    o fechamento de i com o fechamento de i+horizon. Por isso o resultado só
    existe em ``open_time + (horizon + 1) * bar_ms``.
    """
    mask = (times >= start) & (times < end)
    if label_before is not None:
        mask = mask & (times + (horizon + 1) * bar_ms < label_before)
    return mask


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return float(sum(values) / len(values))


def walk_forward(dirs: np.ndarray, probs: np.ndarray, y: np.ndarray, times: np.ndarray, interval: str, horizon: int) -> dict:
    t0, dev_end, _confirm_end, _t1 = split_bounds(times)
    folds, search_end = make_folds(t0, dev_end, interval)
    bar = INTERVAL_MS[interval]
    scored = []
    for fold in folds:
        val_cal = purged_mask(times, *fold["val_cal"], horizon, bar, fold["val_tau"][0]) & np.isfinite(y)
        val_tau = purged_mask(times, *fold["val_tau"], horizon, bar, fold["test"][0]) & np.isfinite(y)
        test = purged_mask(times, *fold["test"], horizon, bar, fold["test"][1]) & np.isfinite(y)
        weights = weights_from_hits(dirs, y, val_cal)
        tau = choose_tau(
            dirs, probs, weights, y, val_tau,
            PROTOCOL["tau_grid"],
            quorum=float(PROTOCOL["quorum"]),
            min_voters=int(PROTOCOL["min_voters"]),
            min_signals=int(PROTOCOL["min_signals_fold"]),
            max_coverage=float(PROTOCOL["max_coverage"]),
        )
        pred = chair_arrays(dirs, probs, weights, tau, float(PROTOCOL["quorum"]), int(PROTOCOL["min_voters"]))
        row = score_signals(pred["signal"], y, test)
        row["tau"] = tau
        row["weights"] = weights.tolist()
        scored.append(row)
    usable = [row for row in scored if row["n"] >= int(PROTOCOL["min_signals_fold"])]
    lbs = [row["wilson_lb"] for row in usable if row.get("wilson_lb") is not None]
    covs = [row["coverage"] for row in usable]
    mean_lb = _mean(lbs)
    mean_cov = _mean(covs) or 0.0
    eligible = (
        len(usable) >= int(PROTOCOL["min_folds"])
        and mean_lb is not None
        and mean_lb > float(PROTOCOL["min_wilson_lb_select"])
        and mean_cov <= float(PROTOCOL["max_coverage"])
    )
    return {
        "folds": len(scored),
        "usable_folds": len(usable),
        "mean_wilson_lb": mean_lb,
        "mean_coverage": mean_cov,
        "oos_signals": int(sum(row["n"] for row in scored)),
        "oos_hits": int(sum(row["hits"] for row in scored)),
        "eligible": bool(eligible),
        "search_end_ms": search_end,
        "dev_end_ms": dev_end,
        "fold_detail": [{k: v for k, v in row.items() if k != "weights"} for row in scored],
    }


def freeze_on_prefix(dirs, probs, y, times, end_ms: int, interval: str, horizon: int) -> dict:
    """Pesos e limiar só com dados anteriores a end_ms."""
    bar = INTERVAL_MS[interval]
    val_tau_start = end_ms - int(PROTOCOL["val_tau_days"]) * DAY_MS
    val_cal_start = val_tau_start - int(PROTOCOL["val_cal_days"]) * DAY_MS
    val_cal = purged_mask(times, val_cal_start, val_tau_start, horizon, bar, val_tau_start) & np.isfinite(y) & (times < end_ms)
    val_tau = purged_mask(times, val_tau_start, end_ms, horizon, bar, end_ms) & np.isfinite(y)
    weights = weights_from_hits(dirs, y, val_cal)
    tau = choose_tau(
        dirs, probs, weights, y, val_tau,
        PROTOCOL["tau_grid"],
        quorum=float(PROTOCOL["quorum"]),
        min_voters=int(PROTOCOL["min_voters"]),
        min_signals=int(PROTOCOL["min_signals_fold"]),
        max_coverage=float(PROTOCOL["max_coverage"]),
    )
    return {"weights": weights, "tau": tau, "val_cal_start": val_cal_start, "interval": interval, "horizon": horizon}


def apply_frozen(dirs, probs, y, times, start_ms: int, end_ms: int, frozen: dict, names: list[str]) -> dict:
    bar = INTERVAL_MS[frozen["interval"]]
    horizon = int(frozen["horizon"])
    mask = (
        (times >= start_ms)
        & (times < end_ms)
        & (times + (horizon + 1) * bar < end_ms)
        & np.isfinite(y)
    )
    pred = chair_arrays(
        dirs, probs, frozen["weights"], frozen["tau"], float(PROTOCOL["quorum"]), int(PROTOCOL["min_voters"])
    )
    scored = score_signals(pred["signal"], y, mask)
    unit = []
    idx = np.where(mask & np.isin(pred["signal"], ["COMPRA", "VENDA"]))[0]
    for i in idx:
        won = (pred["signal"][i] == "COMPRA" and y[i] == 1) or (pred["signal"][i] == "VENDA" and y[i] == 0)
        unit.append(1.0 if won else -1.0)
    return {"score": scored, "unit_returns": unit, "signals": pred["signal"][mask].tolist(), "names": names}
