"""Comitê de analistas e cadeira. Quórum ou AGUARDAR."""

from __future__ import annotations

import numpy as np

from .stats import wilson_interval

# Votos direcionais independentes; volatilidade permanece filtro de regime separado.
CLASSICAL = ("tendencia", "candle", "momentum", "suporte_resistencia", "pullback")


def _sign_to_p(direction: np.ndarray, strength: np.ndarray) -> np.ndarray:
    mag = np.tanh(np.abs(strength))
    p = np.full(len(direction), 0.5)
    p[direction > 0] = 0.5 + 0.5 * mag[direction > 0]
    p[direction < 0] = 0.5 - 0.5 * mag[direction < 0]
    return p


def classical_votes(open_: np.ndarray, high: np.ndarray, low: np.ndarray, close: np.ndarray) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    n = len(close)
    ret1 = np.full(n, np.nan)
    ret1[1:] = close[1:] / np.maximum(close[:-1], 1e-12) - 1.0
    ret10 = np.full(n, np.nan)
    if n > 10:
        ret10[10:] = close[10:] / np.maximum(close[:-10], 1e-12) - 1.0
    log_c = np.log(np.maximum(close, 1e-12))
    slope = np.full(n, np.nan)
    if n >= 10:
        x = np.arange(10, dtype=float)
        x = x - x.mean()
        var_x = float(np.dot(x, x))
        slope[9:] = np.convolve(log_c, x[::-1], mode="valid") / var_x
    vol = np.full(n, np.nan)
    if n >= 20:
        r = np.nan_to_num(ret1, nan=0.0)
        c1 = np.cumsum(np.insert(r, 0, 0.0))
        c2 = np.cumsum(np.insert(r * r, 0, 0.0))
        mean = (c1[20:] - c1[:-20]) / 20
        var = np.maximum((c2[20:] - c2[:-20]) / 20 - mean * mean, 0)
        vol[19:] = np.sqrt(var)
    med = np.full(n, np.nan)
    finite_vol = np.where(np.isfinite(vol), vol, np.nan)
    for i in range(40, n):
        window = finite_vol[i - 40 : i]
        window = window[np.isfinite(window)]
        if len(window):
            med[i] = float(np.median(window))

    trend_dir = np.zeros(n)
    trend_dir[np.isfinite(slope) & (slope > 0)] = 1
    trend_dir[np.isfinite(slope) & (slope < 0)] = -1
    trend_p = _sign_to_p(trend_dir, np.nan_to_num(slope, nan=0.0) * 100)

    mom_dir = np.zeros(n)
    mom_dir[np.isfinite(ret10) & (ret10 > 0)] = 1
    mom_dir[np.isfinite(ret10) & (ret10 < 0)] = -1
    mom_p = _sign_to_p(mom_dir, np.nan_to_num(ret10, nan=0.0) * 50)

    high_vol = np.isfinite(vol) & np.isfinite(med) & (vol > 1.5 * np.maximum(med, 1e-8))
    vol_dir = mom_dir.copy()
    vol_dir[high_vol] = 0
    vol_p = _sign_to_p(vol_dir, np.nan_to_num(ret10, nan=0.0) * 50)

    bull_eng = np.zeros(n, dtype=bool)
    bear_eng = np.zeros(n, dtype=bool)
    if n > 1:
        prev_bear = close[:-1] < open_[:-1]
        prev_bull = close[:-1] > open_[:-1]
        bull_eng[1:] = prev_bear & (close[1:] > open_[1:]) & (close[1:] >= open_[:-1]) & (open_[1:] <= close[:-1])
        bear_eng[1:] = prev_bull & (close[1:] < open_[1:]) & (close[1:] <= open_[:-1]) & (open_[1:] >= close[:-1])
    candle_dir = np.zeros(n)
    candle_dir[bull_eng] = 1
    candle_dir[bear_eng] = -1
    candle_p = _sign_to_p(candle_dir, np.ones(n))

    prior_high = np.full(n, np.nan)
    prior_low = np.full(n, np.nan)
    if n > 21:
        from numpy.lib.stride_tricks import sliding_window_view

        prior_high[20:] = sliding_window_view(high, 20)[:-1].max(axis=1)
        prior_low[20:] = sliding_window_view(low, 20)[:-1].min(axis=1)
    sr_dir = np.zeros(n)
    sr_dir[np.isfinite(prior_high) & (close > prior_high)] = 1
    sr_dir[np.isfinite(prior_low) & (close < prior_low)] = -1
    sr_p = _sign_to_p(sr_dir, np.ones(n) * 0.8)

    pull_dir = np.zeros(n)
    pull_dir[(trend_dir > 0) & np.isfinite(ret1) & (ret1 < 0) & ~high_vol] = 1
    pull_dir[(trend_dir < 0) & np.isfinite(ret1) & (ret1 > 0) & ~high_vol] = -1
    pull_p = _sign_to_p(pull_dir, np.ones(n) * 0.6)

    return {
        "tendencia": (trend_dir, trend_p),
        "candle": (candle_dir, candle_p),
        "momentum": (mom_dir, mom_p),
        "volatilidade": (vol_dir, vol_p),
        "suporte_resistencia": (sr_dir, sr_p),
        "pullback": (pull_dir, pull_p),
    }


def classical_votes_contiguous(
    open_time_ms: np.ndarray,
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    expected_interval_ms: int,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Votos de pesquisa reiniciados em cada segmento temporal contínuo."""
    times = np.asarray(open_time_ms, dtype=np.int64)
    arrays = [np.asarray(values) for values in (open_, high, low, close)]
    if any(len(values) != len(times) for values in arrays):
        raise ValueError("OHLC e timestamps devem ter o mesmo tamanho")
    names = ("tendencia", "candle", "momentum", "volatilidade", "suporte_resistencia", "pullback")
    output = {
        name: (np.zeros(len(times), dtype=float), np.full(len(times), 0.5, dtype=float))
        for name in names
    }
    if len(times) == 0:
        return output
    starts = [0] + (np.flatnonzero(np.diff(times) != int(expected_interval_ms)) + 1).tolist()
    ends = starts[1:] + [len(times)]
    for start, end in zip(starts, ends):
        segment = classical_votes(*(values[start:end] for values in arrays))
        for name in names:
            direction, probability = segment[name]
            output[name][0][start:end] = direction
            output[name][1][start:end] = probability
    return output


def stack_votes(votes: dict[str, tuple[np.ndarray, np.ndarray]], names: list[str]) -> tuple[np.ndarray, np.ndarray]:
    dirs = np.vstack([votes[name][0] for name in names])
    probs = np.vstack([votes[name][1] for name in names])
    return dirs, probs


def weights_from_hits(dirs: np.ndarray, y: np.ndarray, mask: np.ndarray, min_n: int = 15) -> np.ndarray:
    dirs = np.asarray(dirs, dtype=float)
    y = np.asarray(y, dtype=float)
    mask = np.asarray(mask, dtype=bool)
    if dirs.ndim != 2 or y.ndim != 1 or mask.ndim != 1 or dirs.shape[1] != len(y) or len(y) != len(mask):
        raise ValueError("committee calibration arrays have inconsistent shapes")
    if isinstance(min_n, bool) or not isinstance(min_n, (int, np.integer)) or min_n < 1:
        raise ValueError("min_n must be a positive integer")
    weights = np.zeros(dirs.shape[0])
    for i in range(dirs.shape[0]):
        m = mask & (dirs[i] != 0) & np.isfinite(y) & np.isin(y, (0, 1))
        if int(m.sum()) < min_n:
            continue
        pred_up = dirs[i][m] > 0
        hit = float(np.mean(pred_up == (y[m] == 1)))
        weights[i] = max(hit - 0.5, 0.0)
    return weights


def chair_arrays(
    dirs: np.ndarray,
    probs: np.ndarray,
    weights: np.ndarray,
    tau: float,
    quorum: float = 0.67,
    min_voters: int = 3,
) -> dict[str, np.ndarray]:
    dirs = np.asarray(dirs, dtype=float)
    probs = np.asarray(probs, dtype=float)
    weights = np.asarray(weights, dtype=float)
    if dirs.ndim != 2 or probs.shape != dirs.shape or weights.ndim != 1 or len(weights) != dirs.shape[0]:
        raise ValueError("committee arrays have inconsistent shapes")
    if not np.isfinite(tau) or not 0.0 <= tau <= 1.0:
        raise ValueError("tau must be finite and between 0 and 1")
    if not np.isfinite(quorum) or not 0.0 < quorum <= 1.0:
        raise ValueError("quorum must be finite and in (0, 1]")
    if isinstance(min_voters, bool) or not isinstance(min_voters, (int, np.integer)) or not 1 <= min_voters <= dirs.shape[0]:
        raise ValueError("min_voters must be an integer within committee size")
    # Invalid model outputs are abstentions, never votes or confidence.
    valid = (
        np.isfinite(dirs) & np.isin(dirs, (-1.0, 0.0, 1.0))
        & np.isfinite(probs) & (probs >= 0.0) & (probs <= 1.0)
    )
    safe_dirs = np.where(valid, dirs, 0.0)
    safe_probs = np.where(valid, probs, 0.5)
    safe_weights = np.where(np.isfinite(weights) & (weights > 0.0), weights, 0.0)
    w = safe_weights.reshape(-1, 1)
    active = (safe_dirs != 0) & valid & (w > 0)
    w_eff = np.where(active, w, 0.0)
    w_sum = w_eff.sum(axis=0)
    w_up = np.where(active & (safe_dirs > 0), w, 0.0).sum(axis=0)
    w_down = np.where(active & (safe_dirs < 0), w, 0.0).sum(axis=0)
    voters = active.sum(axis=0)
    side = np.where(w_up >= w_down, 1, -1)
    agree = np.maximum(w_up, w_down)
    consensus = np.divide(agree, w_sum, out=np.zeros_like(w_sum), where=w_sum > 0)
    p_up = np.divide((w_eff * safe_probs).sum(axis=0), w_sum, out=np.full_like(w_sum, 0.5, dtype=float), where=w_sum > 0)
    lean = np.where(p_up >= 0.5, 1, -1)
    take = (voters >= min_voters) & (consensus >= quorum) & (np.abs(p_up - 0.5) >= tau) & (w_sum > 0) & (lean == side)
    signal = np.full(dirs.shape[1], "AGUARDAR", dtype=object)
    signal[take & (side > 0)] = "COMPRA"
    signal[take & (side < 0)] = "VENDA"
    return {"signal": signal, "p_up": p_up, "consensus": consensus, "voters": voters}


def score_signals(signal: np.ndarray, y: np.ndarray, mask: np.ndarray) -> dict:
    signal = np.asarray(signal, dtype=object)
    y = np.asarray(y, dtype=float)
    mask = np.asarray(mask, dtype=bool)
    if signal.ndim != 1 or y.ndim != 1 or mask.ndim != 1 or not (len(signal) == len(y) == len(mask)):
        raise ValueError("signal scoring arrays have inconsistent shapes")
    valid_labels = np.isfinite(y) & np.isin(y, (0, 1))
    m = mask & valid_labels & np.isin(signal, ["COMPRA", "VENDA"])
    opportunities = int((mask & valid_labels).sum())
    acted = int(m.sum())
    if acted == 0:
        return {"n": 0, "hits": 0, "losses": 0, "hit_rate": None, "wilson": None, "coverage": 0.0, "opportunities": opportunities}
    pred_up = signal[m] == "COMPRA"
    hits = int(np.sum(pred_up == (y[m] == 1)))
    losses = acted - hits
    interval = wilson_interval(hits, acted)
    return {
        "n": acted,
        "hits": hits,
        "losses": losses,
        "hit_rate": hits / acted,
        "wilson": interval,
        "wilson_lb": None if interval is None else interval[0],
        "wilson_ub": None if interval is None else interval[1],
        "coverage": acted / opportunities if opportunities else 0.0,
        "opportunities": opportunities,
    }


def choose_tau(dirs, probs, weights, y, mask, grid, quorum=0.67, min_voters=3, min_signals=15, max_coverage=0.40) -> float:
    best_tau = None
    best_lb = -1.0
    for tau in grid:
        scored = score_signals(chair_arrays(dirs, probs, weights, tau, quorum, min_voters)["signal"], y, mask)
        if scored["n"] < min_signals or scored["coverage"] > max_coverage:
            continue
        lb = scored["wilson_lb"] if scored["wilson_lb"] is not None else -1
        if lb > best_lb:
            best_lb = lb
            best_tau = tau
    if best_tau is None:
        return 1.0  # impossível: a cadeira fica em AGUARDAR
    return float(best_tau)


def rationale_for(name: str, direction: int, p_up: float) -> str:
    text = {
        "tendencia": "inclinação do log-preço nas últimas 10 barras",
        "candle": "engolfo de alta ou de baixa na última barra fechada",
        "momentum": "retorno das últimas 10 barras",
        "volatilidade": "momentum só se a volatilidade não estiver elevada",
        "suporte_resistencia": "rompimento da máxima ou mínima das 20 barras anteriores",
        "pullback": "recuo curto contra a tendência, fora de volatilidade alta",
        "ml_gbm": "árvore boosting calibrada só com o passado do fold",
        "rede_neural": "rede na sequência recente do gráfico; peso só se agregar validação",
        "contexto": "contexto externo atrasado; não substitui o candle XGlobal",
        "ollama": "modelo local; peso zero até validação forward",
        "gemini_free": "API gratuita; peso zero até validação forward",
    }.get(name, name)
    side = "COMPRA" if direction > 0 else "VENDA" if direction < 0 else "ABSTÉM"
    return f"{side}. {text}. p(alta)={p_up:.2f}."
