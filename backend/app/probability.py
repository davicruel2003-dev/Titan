"""Probabilidade calibrada fora da amostra. Não certifica e não mexe no paper principal.

Platt e isotônica são ajustados só em fatias passadas. O limiar sai do desenvolvimento.
"""

from __future__ import annotations

import numpy as np

from .features import NAMES, causal_matrix, vertical_labels
from .protocol import DAY_MS, INTERVAL_MS
from .stats import wilson_interval
from .walkforward import make_folds, purged_mask, split_bounds

HORIZON = 1
# 20 barras de aquecimento dos recursos + 80 rótulos anteriores válidos
# + 2 barras para excluir o rótulo ainda não encerrado e o alvo atual.
MIN_LIVE_CALIBRATION_BARS = 102
TAU_GRID = (0.52, 0.55, 0.58, 0.60)
FALLBACK_TAU = 0.55
FEATURE_NAMES = ("ret_1", "ret_5", "ret_10", "vol_20", "vol_ratio", "rsi_14", "slope_10")
FEATURE_INDEX = tuple(NAMES.index(name) for name in FEATURE_NAMES)
BINS = (0.0, 0.40, 0.45, 0.50, 0.55, 0.60, 0.70, 1.01)
STAKE_FRACTION_OF_START = 0.02
EXPERIMENTAL_START = 20.0


def brier_score(prob: np.ndarray, y: np.ndarray) -> float | None:
    try:
        prob = np.asarray(prob, dtype=float)
        y = np.asarray(y, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return None
    if prob.ndim != 1 or y.ndim != 1 or prob.shape != y.shape or len(prob) == 0:
        return None
    mask = (
        np.isfinite(prob)
        & (prob >= 0.0)
        & (prob <= 1.0)
        & np.isfinite(y)
        & np.isin(y, (0.0, 1.0))
    )
    if not mask.all():
        return None
    return float(np.mean((prob - y) ** 2))


def break_even(payout_profit_fraction: float) -> float:
    try:
        payout = float(payout_profit_fraction)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("payout hipotético inválido") from exc
    if not np.isfinite(payout) or payout <= 0.0:
        raise ValueError("payout hipotético inválido")
    return 1.0 / (1.0 + payout)


def expected_value(p_win: float, payout_profit_fraction: float) -> float:
    """EV por unidade de stake: p * payout - (1 - p). Não é lucro autenticado."""
    try:
        probability = float(p_win)
        payout = float(payout_profit_fraction)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("probabilidade ou payout hipotético inválido") from exc
    if not np.isfinite(probability) or not 0.0 <= probability <= 1.0:
        raise ValueError("probabilidade fora de [0, 1]")
    if not np.isfinite(payout) or payout <= 0.0:
        raise ValueError("payout hipotético inválido")
    return probability * payout - (1.0 - probability)


def suggest(p_up: float, threshold: float, payout_profit_fraction: float | None) -> dict:
    """Sugestão não certificada. O break-even, se houver payout, pode forçar AGUARDAR."""
    valid_inputs = True
    try:
        p_up = float(p_up)
        threshold = float(threshold)
    except (TypeError, ValueError, OverflowError):
        p_up, threshold = 0.5, FALLBACK_TAU
        valid_inputs = False
    if not np.isfinite(p_up) or not 0.0 <= p_up <= 1.0:
        p_up = 0.5
        valid_inputs = False
    if not np.isfinite(threshold) or not 0.5 < threshold <= 1.0:
        threshold = FALLBACK_TAU
        valid_inputs = False
    if payout_profit_fraction is not None:
        try:
            payout_profit_fraction = float(payout_profit_fraction)
        except (TypeError, ValueError, OverflowError):
            payout_profit_fraction = None
            valid_inputs = False
        if payout_profit_fraction is None or not np.isfinite(payout_profit_fraction) or payout_profit_fraction <= 0.0:
            payout_profit_fraction = None
            valid_inputs = False
    if not valid_inputs:
        p_up = 0.5
    p_down = 1.0 - p_up
    if p_up >= threshold and p_up >= p_down:
        side, p_side = "COMPRA", p_up
    elif p_down >= threshold and p_down > p_up:
        side, p_side = "VENDA", p_down
    else:
        side, p_side = "AGUARDAR", max(p_up, p_down)
        reason = f"p={p_side:.3f} não ultrapassa o limiar {threshold:.2f} definido no desenvolvimento"
        return _suggestion(side, p_up, p_down, p_side, threshold, payout_profit_fraction, reason)
    if payout_profit_fraction is not None:
        line = break_even(payout_profit_fraction)
        if p_side < line:
            reason = (
                f"p={p_side:.3f} está abaixo do break-even {line:.3f} "
                f"do payout hipotético {payout_profit_fraction:.2f}"
            )
            return _suggestion("AGUARDAR", p_up, p_down, p_side, threshold, payout_profit_fraction, reason)
    reason = f"p={p_side:.3f} ultrapassa o limiar {threshold:.2f} do desenvolvimento"
    return _suggestion(side, p_up, p_down, p_side, threshold, payout_profit_fraction, reason)


def _suggestion(side, p_up, p_down, p_side, threshold, payout, reason) -> dict:
    ev = None if payout is None else expected_value(p_side if side != "AGUARDAR" else max(p_up, p_down), payout)
    if side == "AGUARDAR" and payout is not None:
        ev = expected_value(max(p_up, p_down), payout)
    return {
        "suggestion": side,
        "p_up": p_up,
        "p_down": p_down,
        "p_side": p_side,
        "threshold": threshold,
        "payout_profit_fraction": payout,
        "payout_label": "HIPOTÉTICO — NÃO AUTENTICADO" if payout is not None else "NÃO AUTENTICADO",
        "break_even": None if payout is None else break_even(payout),
        "ev_unit": ev,
        "reason": reason,
        "certified": False,
    }


def seal_text(hit_rate: float | None, interval: tuple[float, float] | None, n: int) -> str:
    if hit_rate is None or interval is None or n <= 0:
        return "NÃO CERTIFICADO — probabilidade estimada, acerto histórico indisponível (n=0)"
    return (
        "NÃO CERTIFICADO — probabilidade estimada, acerto histórico "
        f"{hit_rate * 100:.1f}% (IC {interval[0] * 100:.1f}–{interval[1] * 100:.1f}, n={n})"
    )


def monte_carlo(
    hit_rate: float,
    payout_profit_fraction: float,
    *,
    start: float = EXPERIMENTAL_START,
    stake_fraction: float = STAKE_FRACTION_OF_START,
    goal_mid: float = 120.0,
    goal_final: float = 1000.0,
    n_paths: int = 1000,
    max_steps: int = 2500,
    seed: int = 0,
) -> dict:
    """Stake fixa em dólares: fração do capital inicial, sem aumento depois de perda ou de ganho."""
    if not 0.0 <= hit_rate <= 1.0:
        raise ValueError("taxa de acerto fora de [0, 1]")
    if payout_profit_fraction <= 0:
        raise ValueError("payout hipotético inválido")
    stake = start * stake_fraction
    rng = np.random.default_rng(int(seed))
    balance = np.full(n_paths, float(start))
    hit_mid = np.zeros(n_paths, dtype=bool)
    hit_final = np.zeros(n_paths, dtype=bool)
    ruined = np.zeros(n_paths, dtype=bool)
    alive = np.ones(n_paths, dtype=bool)
    for _ in range(max_steps):
        if not alive.any():
            break
        win = rng.random(n_paths) < hit_rate
        delta = np.where(win, stake * payout_profit_fraction, -stake)
        balance = np.where(alive, balance + delta, balance)
        hit_mid |= balance >= goal_mid
        hit_final |= balance >= goal_final
        ruined |= balance < stake
        alive = ~(ruined | hit_final)
    return {
        "seed": int(seed),
        "n_paths": int(n_paths),
        "max_steps": int(max_steps),
        "hit_rate": float(hit_rate),
        "payout_profit_fraction": float(payout_profit_fraction),
        "payout_label": "HIPOTÉTICO — NÃO AUTENTICADO",
        "start": float(start),
        "stake": float(stake),
        "stake_rule": "fração fixa do capital inicial, em dólares constantes; não é Kelly e não sobe depois de perda",
        "p_reach_120": float(hit_mid.mean()),
        "p_reach_1000": float(hit_final.mean()),
        "p_ruin": float(ruined.mean()),
        "premise": (
            "Cada caminho usa a taxa de acerto informada e o payout hipotético, com stake fixa. "
            "Não é promessa, não usa payout autenticado e não certifica os 80%."
        ),
    }


def _design(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    X = np.asarray(X, dtype=float)
    y = np.asarray(y, dtype=float)
    if X.ndim != 2 or y.ndim != 1 or X.shape[0] != y.shape[0]:
        raise ValueError("X e y precisam ter dimensões alinhadas")
    usable = np.isfinite(X).all(axis=1) & np.isfinite(y) & np.isin(y, (0.0, 1.0))
    return usable


def _fit_pair(x_train, y_train, x_cal, y_cal, method: str):
    from sklearn.isotonic import IsotonicRegression
    from sklearn.linear_model import LogisticRegression

    # Defesa local: este ajuste também pode ser chamado fora de _rows().
    try:
        x_train = np.asarray(x_train, dtype=float)
        y_train = np.asarray(y_train, dtype=float)
        x_cal = np.asarray(x_cal, dtype=float)
        y_cal = np.asarray(y_cal, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return None
    if (
        x_train.ndim != 2
        or x_cal.ndim != 2
        or y_train.ndim != 1
        or y_cal.ndim != 1
        or x_train.shape[0] != y_train.shape[0]
        or x_cal.shape[0] != y_cal.shape[0]
        or x_train.shape[1] == 0
        or x_cal.shape[1] != x_train.shape[1]
    ):
        return None
    train_valid = np.isfinite(x_train).all(axis=1) & np.isfinite(y_train) & np.isin(y_train, (0.0, 1.0))
    cal_valid = np.isfinite(x_cal).all(axis=1) & np.isfinite(y_cal) & np.isin(y_cal, (0.0, 1.0))
    x_train, y_train = x_train[train_valid], y_train[train_valid]
    x_cal, y_cal = x_cal[cal_valid], y_cal[cal_valid]
    if len(x_train) < 40 or len(np.unique(y_train)) < 2:
        return None
    base = LogisticRegression(max_iter=400, alpha=0.5)
    try:
        base.fit(x_train, y_train.astype(int))
        raw_cal = base.predict_proba(x_cal)[:, 1] if len(x_cal) > 0 else np.empty((0,), dtype=float)
    except (ValueError, TypeError, FloatingPointError, ArithmeticError):
        return None

    def apply_raw(x):
        try:
            values = np.asarray(x, dtype=float)
            if values.ndim != 2 or values.shape[1] != x_train.shape[1]:
                return np.full(values.shape[0] if values.ndim else 0, 0.5)
            predicted = base.predict_proba(values)[:, 1]
            if not np.isfinite(predicted).all():
                return np.full(len(values), 0.5)
            return np.clip(predicted, 0.01, 0.99)
        except (ValueError, TypeError, FloatingPointError, ArithmeticError):
            try:
                size = len(x)
            except TypeError:
                size = 0
            return np.full(size, 0.5)

    if method == "isotonic" and len(np.unique(y_cal)) > 1 and len(y_cal) >= 80:
        try:
            iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
            iso.fit(raw_cal, y_cal.astype(float))

            def apply(x):
                return np.clip(iso.predict(base.predict_proba(x)[:, 1]), 0.0, 1.0)

            return apply
        except (ValueError, TypeError, FloatingPointError, ArithmeticError):
            return apply_raw
    if len(np.unique(y_cal)) < 2 or len(y_cal) < 20:
        return apply_raw
    try:
        platt = LogisticRegression(max_iter=200, alpha=1.0)
        platt.fit(raw_cal.reshape(-1, 1), y_cal.astype(int))

        def apply_platt(x):
            raw = base.predict_proba(x)[:, 1].reshape(-1, 1)
            return platt.predict_proba(raw)[:, 1]

        return apply_platt
    except (ValueError, TypeError, FloatingPointError, ArithmeticError):
        return apply_raw


def _choose_method(x_train, y_train, x_cal, y_cal, x_tau, y_tau) -> str:
    if len(y_tau) < 80:
        return "platt"
    platt = _fit_pair(x_train, y_train, x_cal, y_cal, "platt")
    iso = _fit_pair(x_train, y_train, x_cal, y_cal, "isotonic")
    if platt is None or iso is None:
        return "platt"
    b_platt = brier_score(platt(x_tau), y_tau)
    b_iso = brier_score(iso(x_tau), y_tau)
    if b_iso is not None and b_platt is not None and len(y_tau) >= 500 and b_iso + 1e-4 < b_platt:
        return "isotonic"
    return "platt"


def _choose_tau(prob: np.ndarray, y: np.ndarray) -> float:
    try:
        prob = np.asarray(prob, dtype=float)
        y = np.asarray(y, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return FALLBACK_TAU
    if prob.ndim != 1 or y.ndim != 1 or prob.shape != y.shape:
        return FALLBACK_TAU
    valid = np.isfinite(prob) & (prob >= 0.0) & (prob <= 1.0)
    valid &= np.isfinite(y) & np.isin(y, (0.0, 1.0))
    prob, y = prob[valid], y[valid]
    best_tau = FALLBACK_TAU
    best_lb = -1.0
    found = False
    for tau in TAU_GRID:
        side_up = prob >= tau
        side_down = prob <= (1.0 - tau)
        acted = side_up | side_down
        n = int(acted.sum())
        if n < 15:
            continue
        hits = int(np.sum((side_up & (y == 1)) | (side_down & (y == 0))))
        interval = wilson_interval(hits, n)
        lb = -1.0 if interval is None else interval[0]
        if lb > best_lb:
            best_lb = lb
            best_tau = float(tau)
            found = True
    return best_tau if found else FALLBACK_TAU


def _rows(X, y, mask):
    m = mask & _design(X, y)
    return X[m], y[m]


def calibrated_at(X: np.ndarray, y: np.ndarray, t: int, method: str = "platt") -> float:
    """p(alta) no índice t usando só rótulos que terminam antes de t."""
    try:
        X = np.asarray(X, dtype=float)
        y = np.asarray(y, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return 0.5
    if (
        X.ndim != 2
        or y.ndim != 1
        or X.shape[0] != y.shape[0]
        or isinstance(t, (bool, np.bool_))
        or not isinstance(t, (int, np.integer))
        or not 0 <= t < len(y)
    ):
        return 0.5
    horizon_guard = np.arange(len(y)) + HORIZON < t
    train_pool = horizon_guard & _design(X, y)
    idx = np.where(train_pool)[0]
    if len(idx) < 80 or not np.isfinite(X[t]).all():
        return 0.5
    cut = max(40, int(len(idx) * 0.85))
    train_idx, cal_idx = idx[:cut], idx[cut:]
    if len(cal_idx) < 20:
        cal_idx = train_idx[-20:]
        train_idx = train_idx[:-20]
    apply = _fit_pair(X[train_idx], y[train_idx], X[cal_idx], y[cal_idx], method)
    if apply is None:
        return 0.5
    return float(apply(X[t : t + 1])[0])


def reliability(prob: np.ndarray, y: np.ndarray) -> list[dict]:
    try:
        prob = np.asarray(prob, dtype=float)
        y = np.asarray(y, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return []
    if prob.ndim != 1 or y.ndim != 1 or prob.shape != y.shape:
        return []
    if len(y) > 0 and np.any(np.isfinite(y) & ~np.isin(y, (0.0, 1.0))):
        return []
    valid = (
        np.isfinite(prob)
        & (prob >= 0.0)
        & (prob <= 1.0)
        & np.isfinite(y)
        & np.isin(y, (0.0, 1.0))
    )
    prob, y = prob[valid], y[valid]
    rows = []
    for lo, hi in zip(BINS, BINS[1:]):
        if hi > 1.0:
            mask = (prob >= lo) & (prob <= 1.0) & np.isfinite(y)
        else:
            mask = (prob >= lo) & (prob < hi) & np.isfinite(y)
        n = int(mask.sum())
        hits = int(np.sum(y[mask] == 1)) if n else 0
        interval = wilson_interval(hits, n) if n else None
        rows.append(
            {
                "lo": lo,
                "hi": min(hi, 1.0),
                "n": n,
                "hits": hits,
                "mean_p": None if n == 0 else float(np.mean(prob[mask])),
                "freq_up": None if n == 0 else hits / n,
                "wilson95": None if interval is None else [interval[0], interval[1]],
            }
        )
    return rows


def suggestion_record(prob: np.ndarray, y: np.ndarray, tau: float) -> dict:
    try:
        prob = np.asarray(prob, dtype=float)
        y = np.asarray(y, dtype=float)
        tau = float(tau)
    except (TypeError, ValueError, OverflowError):
        prob = np.array([], dtype=float)
        y = np.array([], dtype=float)
        tau = float("nan")
    if prob.ndim != 1 or y.ndim != 1 or prob.shape != y.shape:
        prob = np.array([], dtype=float)
        y = np.array([], dtype=float)
    valid = np.isfinite(prob) & (prob >= 0.0) & (prob <= 1.0)
    valid &= np.isfinite(y) & np.isin(y, (0.0, 1.0))
    valid &= np.isfinite(tau) and 0.5 < tau <= 1.0
    if len(prob) > 0 and not valid.all():
        return {
            "n": 0,
            "hits": 0,
            "hit_rate": None,
            "wilson95": None,
            "threshold": tau if np.isfinite(tau) and 0.5 < tau <= 1.0 else None,
        }
    side_up = prob >= tau
    side_down = prob <= (1.0 - tau)
    acted = valid & (side_up | side_down)
    n = int(acted.sum())
    hits = int(np.sum(((side_up & (y == 1)) | (side_down & (y == 0))) & acted))
    interval = wilson_interval(hits, n) if n else None
    return {
        "n": n,
        "hits": hits,
        "hit_rate": None if n == 0 else hits / n,
        "wilson95": None if interval is None else [interval[0], interval[1]],
        "threshold": tau if np.isfinite(tau) and 0.5 < tau <= 1.0 else None,
    }

def suggestion_record_by_threshold(prob: np.ndarray, y: np.ndarray, thresholds: np.ndarray) -> dict:
    """Mede decisões OOS com o limiar que estava disponível em cada fold."""
    try:
        prob = np.asarray(prob, dtype=float)
        y = np.asarray(y, dtype=float)
        thresholds = np.asarray(thresholds, dtype=float)
    except (TypeError, ValueError, OverflowError):
        prob = y = thresholds = np.array([], dtype=float)
    if prob.ndim != 1 or y.ndim != 1 or thresholds.ndim != 1:
        raise ValueError("prob, y e thresholds precisam ser vetores")
    if not (prob.shape == y.shape == thresholds.shape):
        raise ValueError("prob, y e thresholds precisam ter o mesmo formato")
    valid = np.isfinite(prob) & np.isfinite(y) & np.isfinite(thresholds)
    valid &= (prob >= 0.0) & (prob <= 1.0) & np.isin(y, (0.0, 1.0))
    valid &= (thresholds > 0.5) & (thresholds <= 1.0)
    side_up = prob >= thresholds
    side_down = prob <= (1.0 - thresholds)
    acted = valid & (side_up | side_down)
    n = int(acted.sum())
    # Apply the mask after combining both directional hit conditions.
    hits = int(np.sum(((side_up & (y == 1)) | (side_down & (y == 0))) & acted))
    interval = wilson_interval(hits, n) if n else None
    return {
        "n": n,
        "hits": hits,
        "hit_rate": None if n == 0 else hits / n,
        "wilson95": None if interval is None else [interval[0], interval[1]],
        "threshold": None,
        "threshold_mode": "por_fold",
    }


def evaluate_frame(times: np.ndarray, open_, high, low, close, volume, interval: str) -> dict:
    Xfull = causal_matrix(times, open_, high, low, close, volume, bar_ms=INTERVAL_MS[interval])
    X = Xfull[:, list(FEATURE_INDEX)]
    y = _labels_on_contiguous_bars(times, close, HORIZON, INTERVAL_MS[interval])
    if len(close) < 200:
        return _empty(interval, "série curta")
    t0, dev_end, confirm_end, t_last = split_bounds(times)
    folds, _search = make_folds(t0, dev_end, interval)
    bar = INTERVAL_MS[interval]
    oos_p: list[np.ndarray] = []
    oos_y: list[np.ndarray] = []
    oos_tau: list[np.ndarray] = []
    last_tau = FALLBACK_TAU
    last_method = "platt"
    for fold in folds:
        tr = purged_mask(times, *fold["train"], HORIZON, bar, fold["val_cal"][0])
        cal = purged_mask(times, *fold["val_cal"], HORIZON, bar, fold["val_tau"][0])
        tau_m = purged_mask(times, *fold["val_tau"], HORIZON, bar, fold["test"][0])
        te = purged_mask(times, *fold["test"], HORIZON, bar, fold["test"][1]) & np.isfinite(y)
        x_tr, y_tr = _rows(X, y, tr)
        x_cal, y_cal = _rows(X, y, cal)
        x_tau, y_tau = _rows(X, y, tau_m)
        x_te, y_te = _rows(X, y, te)
        if len(y_tr) < 80 or len(y_cal) < 20 or len(y_te) < 10:
            continue
        # Não selecionar o calibrador usando val_tau: esse mesmo bloco escolhe o limiar.
        # Até existir um bloco independente para seleção do método, manter Platt fixo.
        method = "platt"
        apply = _fit_pair(x_tr, y_tr, x_cal, y_cal, method)
        if apply is None:
            continue
        p_tau = apply(x_tau) if len(y_tau) else np.array([])
        fold_tau = _choose_tau(p_tau, y_tau) if len(p_tau) else FALLBACK_TAU
        last_tau = fold_tau
        last_method = method
        fold_probabilities = apply(x_te)
        oos_p.append(fold_probabilities)
        oos_y.append(y_te)
        oos_tau.append(np.full(len(y_te), fold_tau, dtype=float))
    pooled_p = np.concatenate(oos_p) if oos_p else np.array([])
    pooled_y = np.concatenate(oos_y) if oos_y else np.array([])
    pooled_tau = np.concatenate(oos_tau) if oos_tau else np.array([])
    hold_p, hold_y = _holdout_predictions(X, y, times, dev_end, confirm_end, bar, last_method)
    seal = suggestion_record(hold_p, hold_y, last_tau) if len(hold_p) else suggestion_record(np.array([]), np.array([]), last_tau)
    pooled = suggestion_record_by_threshold(pooled_p, pooled_y, pooled_tau) if len(pooled_p) else suggestion_record_by_threshold(np.array([]), np.array([]), np.array([]))
    latest_idx = len(close) - 1
    p_up = calibrated_at(X, y, latest_idx, last_method)
    band = _band_for(pooled_p, pooled_y, p_up)
    return {
        "interval": interval,
        "horizon": HORIZON,
        "method": last_method,
        "threshold": last_tau,
        "p_up": p_up,
        "p_down": 1.0 - p_up,
        "brier_oos": brier_score(pooled_p, pooled_y),
        "reliability": reliability(pooled_p, pooled_y) if len(pooled_p) else [],
        "holdout_suggestions": seal,
        "walkforward_suggestions": pooled,
        "oos_n": int(len(pooled_p)),
        "band": band,
        "decision_time_ms": int(times[latest_idx]),
        "seal": seal_text(seal["hit_rate"], None if seal["wilson95"] is None else tuple(seal["wilson95"]), seal["n"]),
        "certified_signal": "AGUARDAR",
    }


def _holdout_predictions(X, y, times, dev_end, confirm_end, bar, method):
    cal_start = dev_end - 2 * DAY_MS
    tau_start = dev_end - DAY_MS
    tr = (times < cal_start) & (times + (HORIZON + 1) * bar < cal_start)
    cal = purged_mask(times, cal_start, tau_start, HORIZON, bar, tau_start)
    te = (times >= dev_end) & (times < confirm_end) & (times + (HORIZON + 1) * bar < confirm_end) & np.isfinite(y)
    x_tr, y_tr = _rows(X, y, tr)
    x_cal, y_cal = _rows(X, y, cal)
    x_te, y_te = _rows(X, y, te)
    apply = _fit_pair(x_tr, y_tr, x_cal, y_cal, method)
    if apply is None or len(y_te) == 0:
        return np.array([]), np.array([])
    return apply(x_te), y_te


def _band_for(prob: np.ndarray, y: np.ndarray, p_up: float) -> dict:
    if len(prob) == 0:
        return {"lo": None, "hi": None, "n": 0, "hits": 0, "hit_rate": None, "wilson95": None}
    for lo, hi in zip(BINS, BINS[1:]):
        upper = 1.0 if hi > 1 else hi
        inside = p_up >= lo and (p_up <= 1.0 if hi > 1 else p_up < hi)
        if not inside:
            continue
        mask = (prob >= lo) & (prob <= 1.0 if hi > 1 else prob < hi) & np.isfinite(y)
        n = int(mask.sum())
        hits = int(np.sum(y[mask] == 1)) if n else 0
        interval = wilson_interval(hits, n) if n else None
        return {
            "lo": lo,
            "hi": upper,
            "n": n,
            "hits": hits,
            "freq_up": None if n == 0 else hits / n,
            "hit_rate": None if n == 0 else hits / n,
            "wilson95": None if interval is None else [interval[0], interval[1]],
            "mean_p": None if n == 0 else float(np.mean(prob[mask])),
        }
    return {"lo": None, "hi": None, "n": 0, "hits": 0, "hit_rate": None, "wilson95": None}


def _empty(interval: str, reason: str) -> dict:
    return {
        "interval": interval,
        "horizon": HORIZON,
        "method": "platt",
        "threshold": FALLBACK_TAU,
        "p_up": 0.5,
        "p_down": 0.5,
        "brier_oos": None,
        "reliability": [],
        "holdout_suggestions": {"n": 0, "hits": 0, "hit_rate": None, "wilson95": None, "threshold": FALLBACK_TAU},
        "walkforward_suggestions": {"n": 0, "hits": 0, "hit_rate": None, "wilson95": None, "threshold": None, "threshold_mode": "por_fold"},
        "oos_n": 0,
        "band": {"n": 0, "hits": 0, "hit_rate": None, "wilson95": None},
        "decision_time_ms": None,
        "seal": seal_text(None, None, 0),
        "certified_signal": "AGUARDAR",
        "reason": reason,
    }


def _labels_on_contiguous_bars(times, close, horizon: int, bar_ms: int) -> np.ndarray:
    """Só rotula vencimentos quando todos os candles do horizonte são adjacentes."""
    raw_times = np.asarray(times)
    raw_close = np.asarray(close)
    if raw_times.ndim != 1 or raw_close.ndim != 1 or len(raw_times) != len(raw_close):
        raise ValueError("times e close precisam ser vetores alinhados")
    if isinstance(horizon, (bool, np.bool_)) or not isinstance(horizon, (int, np.integer)) or horizon <= 0:
        raise ValueError("horizon precisa ser um inteiro positivo")
    if isinstance(bar_ms, (bool, np.bool_)) or not isinstance(bar_ms, (int, np.integer)) or bar_ms <= 0:
        raise ValueError("bar_ms precisa ser um inteiro positivo")
    # Não truncar timestamps fracionários nem aceitar NaN/strings/bools como tempo.
    try:
        numeric_times = raw_times.astype(np.float64)
        close = raw_close.astype(float)
    except (TypeError, ValueError, OverflowError):
        return np.full(len(raw_close), np.nan, dtype=float)
    int64 = np.iinfo(np.int64)
    if (
        raw_times.dtype.kind not in "iuf"
        or not np.isfinite(numeric_times).all()
        or not np.equal(numeric_times, np.floor(numeric_times)).all()
        or np.any(numeric_times < int64.min)
        or np.any(numeric_times >= 2**63)
    ):
        return np.full(len(raw_close), np.nan, dtype=float)
    times = numeric_times.astype(np.int64)
    y = vertical_labels(close, int(horizon))
    # Python int evita overflow de int64 ao comparar timestamps extremos.
    gaps = np.fromiter(
        (int(right) - int(left) for left, right in zip(times[:-1], times[1:])),
        dtype=object,
        count=max(0, len(times) - 1),
    )
    if len(gaps) and any(gap <= 0 for gap in gaps):
        return np.full(len(close), np.nan, dtype=float)
    if len(times) <= horizon:
        return y
    valid = np.ones(len(times) - horizon, dtype=bool)
    for step in range(horizon):
        valid &= np.asarray(gaps[step : step + len(valid)] == bar_ms, dtype=bool)
    y[np.flatnonzero(~valid)] = np.nan
    return y


def latest_probability(times, open_, high, low, close, volume, method: str = "platt", bar_ms: int = 60_000) -> float:
    if len(close) < 80:
        return 0.5
    matrix = causal_matrix(times, open_, high, low, close, volume, bar_ms=bar_ms)
    X = matrix[:, list(FEATURE_INDEX)] if matrix.ndim == 2 and matrix.shape[1] > max(FEATURE_INDEX) else matrix
    y = _labels_on_contiguous_bars(times, close, HORIZON, bar_ms)
    return calibrated_at(X, y, len(close) - 1, method)


def _acted_side(p_up: float, tau: float) -> str:
    try:
        p_up = float(p_up)
        tau = float(tau)
    except (TypeError, ValueError, OverflowError):
        return "AGUARDAR"
    if not np.isfinite(p_up) or not 0.0 <= p_up <= 1.0 or not np.isfinite(tau) or not 0.5 < tau <= 1.0:
        return "AGUARDAR"
    p_down = 1.0 - p_up
    if p_up >= tau and p_up >= p_down:
        return "COMPRA"
    if p_down >= tau and p_down > p_up:
        return "VENDA"
    return "AGUARDAR"


def oos_trades(times: np.ndarray, open_, high, low, close, volume, interval: str) -> list[dict]:
    """Decisões fora da amostra, cada uma contra o fechamento real. Não preenche buracos."""
    Xfull = causal_matrix(times, open_, high, low, close, volume, bar_ms=INTERVAL_MS[interval])
    X = Xfull[:, list(FEATURE_INDEX)]
    y = _labels_on_contiguous_bars(times, close, HORIZON, INTERVAL_MS[interval])
    if len(close) < 200:
        return []
    t0, dev_end, _confirm_end, _t_last = split_bounds(times)
    folds, _search = make_folds(t0, dev_end, interval)
    if not folds:
        return []
    bar = INTERVAL_MS[interval]
    staged: list[tuple[int, float, float]] = []
    for fold in folds:
        tr = purged_mask(times, *fold["train"], HORIZON, bar, fold["val_cal"][0])
        cal = purged_mask(times, *fold["val_cal"], HORIZON, bar, fold["val_tau"][0])
        tau_m = purged_mask(times, *fold["val_tau"], HORIZON, bar, fold["test"][0])
        te = (times >= fold["test"][0]) & (times < fold["test"][1])
        x_tr, y_tr = _rows(X, y, tr)
        x_cal, y_cal = _rows(X, y, cal)
        x_tau, y_tau = _rows(X, y, tau_m)
        idx = np.where(te & np.isfinite(X).all(axis=1) & np.isfinite(y))[0]
        idx = idx[(idx + HORIZON) < len(close)]
        idx = idx[times[idx] + (HORIZON + 1) * bar < fold["test"][1]]
        if len(y_tr) < 80 or len(y_cal) < 20 or len(idx) < 10:
            continue
        # Não selecionar o calibrador usando val_tau: esse mesmo bloco escolhe o limiar.
        # Até existir um bloco independente para seleção do método, manter Platt fixo.
        method = "platt"
        apply = _fit_pair(x_tr, y_tr, x_cal, y_cal, method)
        if apply is None:
            continue
        p_tau = apply(x_tau) if len(y_tau) else np.array([])
        fold_tau = _choose_tau(p_tau, y_tau) if len(p_tau) else FALLBACK_TAU
        probs = apply(X[idx])
        staged.extend((int(i), float(p), float(fold_tau)) for i, p in zip(idx.tolist(), probs.tolist()))
    seen: set[int] = set()
    trades: list[dict] = []
    for i, p_up, fold_tau in staged:
        if i in seen:
            continue
        seen.add(i)
        direction = _acted_side(p_up, fold_tau)
        if direction == "AGUARDAR":
            continue
        entry = float(close[i])
        exit_close = float(close[i + HORIZON])
        if not (entry > 0 and exit_close > 0):
            continue
        if exit_close == entry:
            result = "EMPATE"
        elif (direction == "COMPRA" and exit_close > entry) or (direction == "VENDA" and exit_close < entry):
            result = "WIN"
        else:
            result = "LOSS"
        trades.append(
            {
                "time_ms": int(times[i]),
                "entry": entry,
                "close": exit_close,
                "direction": direction,
                "result": result,
                "interval": interval,
                "horizon": HORIZON,
            }
        )
    trades.sort(key=lambda row: row["time_ms"])
    return trades


def with_suggestion(row: dict, payout_profit_fraction: float | None) -> dict:
    base = suggest(float(row.get("p_up") or 0.5), float(row.get("threshold") or FALLBACK_TAU), payout_profit_fraction)
    band = row.get("band") or {}
    source = band if int(band.get("n") or 0) > 0 else (row.get("holdout_suggestions") or {})
    interval = None if not source.get("wilson95") else tuple(source["wilson95"])
    base["seal"] = seal_text(source.get("hit_rate") if source.get("hit_rate") is not None else source.get("freq_up"), interval, int(source.get("n") or 0))
    base["certified"] = False
    base["certified_signal"] = "AGUARDAR"
    base["brier_oos"] = row.get("brier_oos")
    base["band"] = row.get("band")
    base["method"] = row.get("method")
    base["interval"] = row.get("interval")
    base["horizon"] = row.get("horizon")
    return base
