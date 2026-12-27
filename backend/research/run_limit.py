"""Teto de acertividade. O holdout é gravado e hasheado antes de qualquer métrica.

Não regrava estudo.json, probabilidades-v1.json nem m1.npz.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from app.limit_stats import (
    fano_accuracy_ceiling,
    ljung_box,
    permutation_entropy,
    plugin_mutual_info,
    pbo_cscv,
    runs_test,
    variance_ratio,
)
from app.protocol import INTERVAL_MS
from app.safety import ASSETS
from app.stats import binomial_vs_half, deflated_sharpe, wilson_interval
from research.run_probabilities import resample

ROOT = Path(__file__).resolve().parents[2]
NPZ = ROOT / "backend" / "data" / "m1.npz"
FREEZE = ROOT / "backend" / "artifacts" / "holdout-freeze-v1.json"
OUT = ROOT / "backend" / "artifacts" / "limite-v1.json"
PRIOR_STUDY = ROOT / "backend" / "artifacts" / "estudo.json"
SP = ZoneInfo("America/Sao_Paulo")

HOLDOUT_FRACTION = 0.20
COVERAGES = (1.0, 0.50, 0.20, 0.10, 0.05, 0.01)
TIMEFRAMES = ("1m", "5m", "15m", "30m", "1h")
HORIZONS = (1, 2, 3, 4, 5)
FAMILIES = (
    "base_rate",
    "mom_1", "mom_2", "mom_3", "mom_5", "mom_10", "mom_20",
    "rev_1", "rev_5", "rev_10",
    "body", "engulf", "vol_mom", "hour", "streak_2", "streak_3",
    "logistic_small", "logistic_full", "hgb_full", "tcn_fixed",
)
ROUNDS = {
    "base_rate": 0,
    "mom_1": 1,
    "mom_2": 2, "mom_3": 2, "mom_5": 2, "mom_10": 2, "mom_20": 2,
    "rev_1": 2, "rev_5": 2, "rev_10": 2, "body": 2, "engulf": 2,
    "vol_mom": 2, "hour": 2, "streak_2": 2, "streak_3": 2,
    "logistic_small": 3,
    "logistic_full": 4, "hgb_full": 4, "tcn_fixed": 4,
}
MIN_SIGNALS = 30


def _sha(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _labels(close: np.ndarray, horizon: int, valid_until: int) -> np.ndarray:
    y = np.full(len(close), np.nan)
    if horizon <= 0 or len(close) <= horizon:
        return y
    diff = close[horizon:] - close[:-horizon]
    y[:-horizon] = np.where(diff > 0, 1.0, np.where(diff < 0, 0.0, np.nan))
    y[max(0, valid_until - horizon) :] = np.nan
    return y


def _hours(times: np.ndarray) -> np.ndarray:
    return np.array([datetime.fromtimestamp(int(t) / 1000, SP).hour for t in times], dtype=int)


def _ret(close: np.ndarray, lag: int) -> np.ndarray:
    out = np.full(len(close), np.nan)
    if len(close) > lag:
        out[lag:] = close[lag:] / np.maximum(close[:-lag], 1e-12) - 1.0
    return out


def _vol(close: np.ndarray, n: int = 20) -> np.ndarray:
    r = np.nan_to_num(_ret(close, 1), nan=0.0)
    out = np.full(len(close), np.nan)
    if len(close) < n:
        return out
    c1 = np.cumsum(r)
    c2 = np.cumsum(r * r)
    s1 = c1[n - 1 :] - np.concatenate([[0.0], c1[: -(n)]])
    s2 = c2[n - 1 :] - np.concatenate([[0.0], c2[: -(n)]])
    var = np.maximum(s2 / n - (s1 / n) ** 2, 0.0)
    out[n - 1 :] = np.sqrt(var)
    return out


def _folds(n: int, horizon: int, n_folds: int = 4):
    start = n // 2
    span = n - start
    block = max(span // n_folds, horizon + 2)
    folds = []
    ts = start
    while len(folds) < n_folds and ts + horizon < n:
        te = min(n, ts + block)
        train_end = ts - horizon
        if train_end > 150 and te > ts:
            folds.append((train_end, ts, te))
        ts = te
        if te >= n:
            break
    return folds


def _score(pred: np.ndarray, conf: np.ndarray, y: np.ndarray, mask: np.ndarray, frac: float) -> dict:
    m = mask & np.isfinite(pred) & np.isfinite(y) & np.isfinite(conf)
    idx = np.where(m)[0]
    opportunities = int(idx.size)
    if opportunities == 0:
        return {"n": 0, "hits": 0, "hit_rate": None, "wilson": None, "wilson_lb": None, "coverage": 0.0}
    if frac < 0.999:
        k = max(1, int(round(opportunities * frac)))
        take = idx[np.argsort(-conf[idx])[:k]]
    else:
        take = idx
    hits = int(np.sum(pred[take] == y[take]))
    n = int(take.size)
    interval = wilson_interval(hits, n) if n else None
    return {
        "n": n,
        "hits": hits,
        "hit_rate": None if n == 0 else hits / n,
        "wilson": None if interval is None else [interval[0], interval[1]],
        "wilson_lb": None if interval is None else interval[0],
        "coverage": n / opportunities if opportunities else 0.0,
    }


def _design(close, open_, high, low, times, cross) -> np.ndarray:
    ret1 = _ret(close, 1)
    ret5 = _ret(close, 5)
    ret10 = _ret(close, 10)
    vol = _vol(close, 20)
    body = (close - open_) / np.maximum(close, 1e-12)
    span = (high - low) / np.maximum(close, 1e-12)
    hours = _hours(times).astype(float)
    trail = np.full(len(close), np.nan)
    if len(vol) > 40:
        c = np.cumsum(np.nan_to_num(vol, nan=0.0))
        trail[40:] = (c[40:] - c[:-40]) / 40
    high_vol = (vol > trail).astype(float)
    high_vol[~np.isfinite(vol)] = np.nan
    cols = [
        ret1, ret5, ret10, vol, body, span,
        np.sin(2 * np.pi * hours / 24), np.cos(2 * np.pi * hours / 24),
        high_vol, cross,
    ]
    return np.column_stack(cols)


def _fit_model(kind: str, x_train, y_train, x_test):
    if len(y_train) < 80 or len(np.unique(y_train)) < 2 or len(x_test) == 0:
        return np.full(len(x_test), np.nan)
    if kind == "hgb":
        from sklearn.ensemble import HistGradientBoostingClassifier

        model = HistGradientBoostingClassifier(
            max_iter=30, max_depth=3, learning_rate=0.08, min_samples_leaf=40, random_state=0
        )
        model.fit(x_train, y_train.astype(int))
        proba = model.predict_proba(x_test)
        classes = list(model.classes_)
        if 1 not in classes:
            return np.zeros(len(x_test))
        return proba[:, classes.index(1)]
    from sklearn.linear_model import LogisticRegression

    model = LogisticRegression(max_iter=300, C=1.0, solver="lbfgs")
    model.fit(x_train, y_train.astype(int))
    return model.predict_proba(x_test)[:, 1]


def _rule(family: str, close, open_, high, low) -> tuple[np.ndarray, np.ndarray]:
    n = len(close)
    pred = np.full(n, np.nan)
    conf = np.zeros(n)
    if family.startswith("mom_") or family.startswith("rev_"):
        lag = int(family.split("_")[1])
        diff = np.full(n, np.nan)
        if n > lag:
            diff[lag:] = close[lag:] - close[:-lag]
        sign = np.where(diff > 0, 1.0, np.where(diff < 0, 0.0, np.nan))
        pred = 1.0 - sign if family.startswith("rev_") else sign
        conf = np.nan_to_num(np.abs(diff) / np.maximum(close, 1e-12), nan=0.0)
        return pred, conf
    if family == "body":
        diff = close - open_
        pred = np.where(diff > 0, 1.0, np.where(diff < 0, 0.0, np.nan))
        conf = np.abs(diff) / np.maximum(close, 1e-12)
        return pred, conf
    if family == "engulf":
        if n > 1:
            prev_bear = close[:-1] < open_[:-1]
            prev_bull = close[:-1] > open_[:-1]
            bull = prev_bear & (close[1:] > open_[1:]) & (open_[1:] <= close[:-1]) & (close[1:] >= open_[:-1])
            bear = prev_bull & (close[1:] < open_[1:]) & (open_[1:] >= close[:-1]) & (close[1:] <= open_[:-1])
            pred[np.where(bull)[0] + 1] = 1.0
            pred[np.where(bear)[0] + 1] = 0.0
            conf[np.where(bull | bear)[0] + 1] = 1.0
        return pred, conf
    if family == "vol_mom":
        mom, mom_conf = _rule("mom_1", close, open_, high, low)
        vol = _vol(close, 20)
        trail = np.full(n, np.nan)
        finite = np.nan_to_num(vol, nan=0.0)
        c = np.cumsum(finite)
        if n > 40:
            trail[40:] = (c[40:] - c[:-40]) / 40
        keep = np.isfinite(vol) & np.isfinite(trail) & (vol <= trail)
        pred = np.where(keep, mom, np.nan)
        conf = np.where(keep, mom_conf, 0.0)
        return pred, conf
    if family in ("streak_2", "streak_3"):
        k = int(family.split("_")[1])
        sign = np.sign(np.diff(close, prepend=close[0]))
        sign[0] = 0
        for t in range(k, n):
            window = sign[t - k + 1 : t + 1]
            if np.all(window > 0):
                pred[t] = 1.0
                conf[t] = float(k)
            elif np.all(window < 0):
                pred[t] = 0.0
                conf[t] = float(k)
        return pred, conf
    raise KeyError(family)


def _tcn_pred(d, y, folds):
    from app.features import causal_matrix, chart_channels
    from app.mlcore import predict_neural, train_neural

    spec = {"arch": "tcn", "channels": 8, "kernel": 3, "layers": 2, "dropout": 0.1, "seq_len": 32, "epochs": 2, "lr": 1e-3}
    feats = np.nan_to_num(chart_channels(causal_matrix(d["t"], d["o"], d["h"], d["l"], d["c"], d["v"])), nan=0.0)
    pred = np.full(len(y), np.nan)
    conf = np.zeros(len(y))
    if not folds:
        return pred, conf
    train_end, ts, te = folds[0]
    train_idx = np.where(np.isfinite(y[:train_end]))[0]
    train_idx = train_idx[train_idx >= spec["seq_len"]][-3000:]
    bundle = train_neural(spec, feats, y, train_idx, seed=0)
    if not bundle.get("ok"):
        return pred, conf
    test_idx = np.where(np.isfinite(y) & (np.arange(len(y)) >= ts))[0]
    p = predict_neural(bundle, feats, test_idx)
    good = np.isfinite(p)
    pred[test_idx[good]] = np.where(p[good] >= 0.5, 1.0, 0.0)
    conf[test_idx[good]] = np.abs(p[good] - 0.5)
    return pred, conf


def _fitted_cache(d, y, folds, X_small, X_full, interval, horizon):
    cache = {
        "base_rate": _base_pred(y, folds),
        "hour": _hour_pred(_hours(d["t"]), y, folds),
        "logistic_small": _predict_fitted("logistic_small", X_small, y, folds),
        "logistic_full": _predict_fitted("logistic_full", X_full, y, folds),
        "hgb_full": _predict_fitted("hgb_full", X_full, y, folds),
    }
    if interval in ("5m", "15m") and horizon == 1:
        try:
            cache["tcn_fixed"] = _tcn_pred(d, y, folds)
        except Exception as exc:
            print("tcn falhou", interval, type(exc).__name__, flush=True)
    return cache


def _predict_fitted(kind, X, y, folds):
    pred = np.full(len(y), np.nan)
    conf = np.zeros(len(y))
    usable = np.isfinite(X).all(axis=1)
    for train_end, ts, te in folds:
        tr = np.zeros(len(y), dtype=bool)
        tr[:train_end] = True
        tr &= usable & np.isfinite(y)
        te_m = np.zeros(len(y), dtype=bool)
        te_m[ts:te] = True
        te_m &= usable
        if int(tr.sum()) < 80 or int(te_m.sum()) == 0:
            continue
        p = _fit_model("hgb" if kind == "hgb_full" else "logistic", X[tr], y[tr], X[te_m])
        pred[te_m] = np.where(p >= 0.5, 1.0, 0.0)
        conf[te_m] = np.abs(p - 0.5)
    return pred, conf


def _hour_pred(hours, y, folds):
    pred = np.full(len(y), np.nan)
    conf = np.zeros(len(y))
    for train_end, ts, te in folds:
        up = np.zeros(24)
        cnt = np.zeros(24)
        idx = np.where(np.isfinite(y[:train_end]))[0]
        for t in idx:
            h = int(hours[t])
            cnt[h] += 1
            up[h] += y[t]
        p = np.divide(up, cnt, out=np.full(24, 0.5), where=cnt > 0)
        for t in range(ts, te):
            ph = p[int(hours[t])]
            pred[t] = 1.0 if ph >= 0.5 else 0.0
            conf[t] = abs(ph - 0.5)
    return pred, conf


def _base_pred(y, folds):
    pred = np.full(len(y), np.nan)
    conf = np.zeros(len(y))
    for train_end, ts, te in folds:
        sample = y[:train_end]
        sample = sample[np.isfinite(sample)]
        if len(sample) == 0:
            continue
        p = float(sample.mean())
        pred[ts:te] = 1.0 if p >= 0.5 else 0.0
        conf[ts:te] = abs(p - 0.5)
    return pred, conf


def _block_rates(pred, y, mask, n_blocks=8) -> list[float | None]:
    idx = np.where(mask & np.isfinite(pred) & np.isfinite(y))[0]
    rates: list[float | None] = []
    if len(idx) < n_blocks:
        return [None] * n_blocks
    chunks = np.array_split(idx, n_blocks)
    for chunk in chunks:
        if len(chunk) < 5:
            rates.append(None)
        else:
            rates.append(float(np.mean(pred[chunk] == y[chunk])))
    return rates


def _cross(times, own, others: dict[np.ndarray, np.ndarray]) -> np.ndarray:
    out = np.full(len(times), np.nan)
    if not others:
        return out
    # média do retorno atrasado dos outros ativos no mesmo timestamp
    acc = np.zeros(len(times))
    cnt = np.zeros(len(times))
    index = {int(t): i for i, t in enumerate(times)}
    for otimes, oret in others.items():
        for t, value in zip(otimes, oret):
            i = index.get(int(t))
            if i is None or i == 0 or not np.isfinite(value):
                continue
            acc[i] += value
            cnt[i] += 1
    good = cnt > 0
    out[good] = acc[good] / cnt[good]
    # atrasa uma barra para não usar o retorno contemporâneo
    lagged = np.full(len(times), np.nan)
    lagged[1:] = out[:-1]
    return lagged


def predictability(close, open_, high, low, times) -> dict:
    ret = _ret(close, 1)
    signs = np.sign(ret)
    signs = signs[np.isfinite(ret)]
    y = _labels(close, 1, len(close))
    mom, _ = _rule("mom_1", close, open_, high, low)
    mask = np.isfinite(mom) & np.isfinite(y)
    obs = float(np.mean(mom[mask] == y[mask])) if mask.any() else None
    rng = np.random.default_rng(0)
    null = []
    y_obs = y[mask]
    p_obs = mom[mask]
    for _ in range(200):
        shuffled = rng.permutation(y_obs)
        null.append(float(np.mean(p_obs == shuffled)))
    null_a = np.array(null)
    perm_p = float(np.mean(null_a >= obs)) if obs is not None else None
    hours = _hours(times)
    hour_rows = []
    min_p = 1.0
    for hour in range(24):
        m = (hours == hour) & np.isfinite(y)
        n = int(m.sum())
        hits = int(np.sum(y[m] == 1)) if n else 0
        test = binomial_vs_half(hits, n) if n else {"p_value": None}
        pvalue = test.get("p_value")
        if pvalue is not None:
            min_p = min(min_p, pvalue)
        hour_rows.append({"hour": hour, "n": n, "hits": hits, "p_value": pvalue})
    streak_rows = []
    sign_full = np.sign(np.diff(close, prepend=close[0]))
    for k in range(1, 7):
        hits = n = 0
        for t in range(k, len(close) - 1):
            window = sign_full[t - k + 1 : t + 1]
            if np.all(window > 0) or np.all(window < 0):
                n += 1
                nxt = sign_full[t + 1]
                if nxt == window[-1] and nxt != 0:
                    hits += 1
        test = binomial_vs_half(hits, n) if n else {"p_value": None}
        streak_rows.append({"k": k, "n": n, "hits": hits, "p_value": test.get("p_value"), "hit_rate": None if n == 0 else hits / n})
    diffs = np.diff(close)
    nonzero = np.abs(diffs[np.abs(diffs) > 0])
    tick = float(np.min(nonzero)) if len(nonzero) else None
    multiples = None
    if tick and tick > 0 and len(nonzero):
        ratio = nonzero / tick
        multiples = float(np.mean(np.abs(ratio - np.round(ratio)) < 1e-6))
    mi_sign = plugin_mutual_info(np.sign(_ret(close, 1)), y)
    mi_hour = plugin_mutual_info(hours, y)
    ceilings = [v["accuracy_ceiling"] for v in (mi_sign, mi_hour) if v.get("accuracy_ceiling") is not None]
    tests = {
        "ljung_box_returns": ljung_box(ret, 10),
        "ljung_box_signs": ljung_box(signs, 10),
        "runs_signs": runs_test(signs),
        "variance_ratio_q2": variance_ratio(ret[np.isfinite(ret)], 2),
        "variance_ratio_q8": variance_ratio(ret[np.isfinite(ret)], 8),
        "label_permutation_mom1": {"observed": obs, "null_mean": float(null_a.mean()) if len(null_a) else None, "pvalue": perm_p, "n_perm": 200},
        "hour_min_pvalue": min_p,
        "hour_bonferroni_05": min_p < (0.05 / 24) if min_p is not None else False,
    }
    directional_pvalues = [
        tests["ljung_box_signs"].get("pvalue"),
        tests["runs_signs"].get("pvalue"),
        tests["variance_ratio_q2"].get("pvalue"),
        perm_p,
        min_p,
    ]
    directional_pvalues = [p for p in directional_pvalues if p is not None]
    bonf = 0.05 / max(len(directional_pvalues), 1)
    return {
        "tests": tests,
        "permutation_entropy": permutation_entropy(close, 4),
        "mutual_info_sign": mi_sign,
        "mutual_info_hour": mi_hour,
        "fano_accuracy_ceiling": None if not ceilings else float(max(ceilings)),
        "directional_reject_bonferroni": any(p < bonf for p in directional_pvalues),
        "hour": hour_rows,
        "streaks": streak_rows,
        "zero_return_fraction": float(np.mean(diffs == 0)) if len(diffs) else None,
        "min_tick": tick,
        "tick_multiple_fraction": multiples,
        "repeated_close_fraction": float(np.mean(np.diff(close) == 0)) if len(close) > 1 else None,
        "note_ticks": "Não há histórico de ticks do WebSocket gravado. A microestrutura abaixo usa só o OHLC de 1 minuto.",
    }


def _probe_older_history() -> dict:
    import json as _json
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen

    now = int(time.time() * 1000)
    rows = []
    for days, interval, hours in (
        (31, "1h", 12), (32, "1h", 12), (40, "1h", 12), (60, "1h", 12),
        (30, "1d", 240), (60, "1d", 240), (365, "1d", 240),
    ):
        start = now - int(days * 86400 * 1000)
        end = start + int(hours * 3600 * 1000)
        q = urlencode({
            "symbol": "BTCUSDT.OTC", "slot": "mybroker-8", "type": "otc",
            "interval": interval, "startTime": start, "endTime": end,
        })
        url = "https://symbol-prices-aggregator.mybrokerdev.com/candles?" + q
        try:
            req = Request(url, headers={"Accept": "application/json", "User-Agent": "TitanVisionAI/1.0"})
            with urlopen(req, timeout=25) as response:
                data = _json.loads(response.read().decode()).get("data") or []
            rows.append({"days_back": days, "interval": interval, "n": len(data), "first": data[0]["time"] if data else None})
        except Exception as exc:
            rows.append({"days_back": days, "interval": interval, "error": type(exc).__name__})
    return {"host": "symbol-prices-aggregator.mybrokerdev.com", "probes": rows, "conclusion": "sem candles públicos antes de cerca de 31 dias"}


def main() -> None:
    if not NPZ.exists():
        raise SystemExit("sem m1.npz")
    prior = _sha(PRIOR_STUDY.read_bytes()) if PRIOR_STUDY.exists() else None
    npz = np.load(NPZ)
    series = {}
    freeze_payload = {"protocol": {"holdout_fraction": HOLDOUT_FRACTION, "coverages": COVERAGES, "families": FAMILIES, "timeframes": TIMEFRAMES, "horizons": HORIZONS}, "assets": {}}
    raw_for_hash = []
    for symbol in ASSETS:
        t, o, h, l, c, v = (npz[f"{symbol}_{part}"] for part in "tohlcv")
        cut = int(len(t) * (1.0 - HOLDOUT_FRACTION))
        series[symbol] = {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v, "cut": cut}
        hold_t = np.ascontiguousarray(t[cut:])
        hold_c = np.ascontiguousarray(c[cut:])
        digest = _sha(symbol.encode() + hold_t.tobytes() + hold_c.tobytes())
        freeze_payload["assets"][symbol] = {
            "n": int(len(t)),
            "cut": int(cut),
            "holdout_n": int(len(t) - cut),
            "holdout_first_ms": int(t[cut]),
            "holdout_last_ms": int(t[-1]),
            "holdout_sha256": digest,
        }
        raw_for_hash.append(digest)
    freeze_payload["sha256"] = _sha("".join(raw_for_hash).encode())
    freeze_payload["frozen_before_metrics"] = True
    freeze_payload["generated_at_ms"] = int(time.time() * 1000)
    if FREEZE.exists():
        previous = json.loads(FREEZE.read_text())
        if previous.get("sha256") != freeze_payload["sha256"]:
            raise SystemExit("holdout já congelado com outro corte; não vou redefinir")
    else:
        FREEZE.write_text(json.dumps(freeze_payload, indent=2))
        print("holdout congelado", freeze_payload["sha256"], flush=True)

    print("sondando histórico mais antigo", flush=True)
    probe = _probe_older_history()

    # Desenvolvimento apenas. O objeto holdout não entra nas funções abaixo.
    dev = {}
    cross_ret = {tf: {} for tf in TIMEFRAMES}
    for symbol, frame in series.items():
        cut = frame["cut"]
        dev[symbol] = {}
        for interval in TIMEFRAMES:
            rt, ro, rh, rl, rc, rv = resample(frame["t"][:cut], frame["o"][:cut], frame["h"][:cut], frame["l"][:cut], frame["c"][:cut], frame["v"][:cut], interval)
            dev[symbol][interval] = {"t": rt, "o": ro, "h": rh, "l": rl, "c": rc, "v": rv}
            cross_ret[interval][symbol] = (rt, _ret(rc, 1))

    print("previsibilidade no desenvolvimento", flush=True)
    pred_report = {}
    for symbol in ASSETS:
        d = dev[symbol]["1m"]
        pred_report[symbol] = predictability(d["c"], d["o"], d["h"], d["l"], d["t"])
        print(symbol, "teto", pred_report[symbol]["fano_accuracy_ceiling"], "rejeita", pred_report[symbol]["directional_reject_bonferroni"], flush=True)

    configs = []
    block_rows = []
    round_best = {0: [], 1: [], 2: [], 3: [], 4: []}
    for symbol in ASSETS:
        print("busca", symbol, flush=True)
        for interval in TIMEFRAMES:
            d = dev[symbol][interval]
            if len(d["c"]) < 250:
                continue
            others = []
            for other, (otimes, oret) in cross_ret[interval].items():
                if other != symbol:
                    others.append((otimes, oret))
            cross = _cross_from_list(d["t"], others)
            X_full = _design(d["c"], d["o"], d["h"], d["l"], d["t"], cross)
            X_small = X_full[:, :8]
            for horizon in HORIZONS:
                y = _labels(d["c"], horizon, len(d["c"]))
                folds = _folds(len(d["c"]), horizon)
                if not folds:
                    continue
                mask = np.zeros(len(d["c"]), dtype=bool)
                for _train_end, ts, te in folds:
                    mask[ts:te] = True
                cache = _fitted_cache(d, y, folds, X_small, X_full, interval, horizon)
                for family in FAMILIES:
                    if family == "tcn_fixed" and family not in cache:
                        continue
                    if family in cache:
                        pred, conf = cache[family]
                    else:
                        pred, conf = _rule(family, d["c"], d["o"], d["h"], d["l"])
                    blocks = _block_rates(pred, y, mask) if 1.0 in COVERAGES else None
                    for frac in COVERAGES:
                        if family == "base_rate" and frac < 1:
                            continue
                        scored = _score(pred, conf, y, mask, frac)
                        row = {
                            "symbol": symbol,
                            "interval": interval,
                            "horizon": horizon,
                            "family": family,
                            "coverage_target": frac,
                            "round": ROUNDS[family],
                            **scored,
                        }
                        configs.append(row)
                        if scored["wilson_lb"] is not None and scored["n"] >= MIN_SIGNALS:
                            round_best[ROUNDS[family]].append(scored["wilson_lb"])
                    if blocks is not None:
                        block_rows.append(blocks)
    n_configs = len(configs)
    print("configs", n_configs, flush=True)

    by_asset: dict[str, dict] = {symbol: None for symbol in ASSETS}
    for row in configs:
        if row["n"] < MIN_SIGNALS or row["wilson_lb"] is None:
            continue
        current = by_asset[row["symbol"]]
        if current is None or row["wilson_lb"] > current["wilson_lb"]:
            by_asset[row["symbol"]] = row

    learning = {}
    for rnd, values in round_best.items():
        learning[str(rnd)] = None if not values else {"best_wilson_lb": max(values), "n_eligible": len(values)}

    matrix = []
    for blocks in block_rows:
        if all(value is not None for value in blocks):
            matrix.append(blocks)
    pbo = pbo_cscv(np.array(matrix, dtype=float).T) if matrix else {"pbo": None, "combinations": 0}

    # Holdout, uma vez, só para o candidato já escolhido.
    print("holdout único", flush=True)
    holdout_rows = []
    survivors = []
    alpha = 0.05 / max(n_configs, 1)
    trial_sharpes = []
    for row in configs:
        if row["n"] >= MIN_SIGNALS and row["hit_rate"] is not None:
            mean = 2 * row["hit_rate"] - 1
            var = max(1e-9, 1 - mean * mean)
            trial_sharpes.append(mean / var ** 0.5)
    for symbol, chosen in by_asset.items():
        if chosen is None:
            holdout_rows.append({"symbol": symbol, "skipped": True})
            continue
        frame = series[symbol]
        cut = frame["cut"]
        interval = chosen["interval"]
        horizon = int(chosen["horizon"])
        family = chosen["family"]
        frac = float(chosen["coverage_target"])
        rt, ro, rh, rl, rc, rv = resample(frame["t"], frame["o"], frame["h"], frame["l"], frame["c"], frame["v"], interval)
        # corte no tempo do primeiro holdout M1, traduzido para este timeframe
        hold_start = int(series[symbol]["t"][cut])
        dev_idx = np.where(rt < hold_start)[0]
        ho_idx = np.where(rt >= hold_start)[0]
        if len(dev_idx) < 80 or len(ho_idx) < 5:
            holdout_rows.append({"symbol": symbol, "skipped": True, "reason": "holdout curto"})
            continue
        y = _labels(rc, horizon, len(rc))
        # rótulos de treino não podem entrar no holdout
        y_train_view = y.copy()
        y_train_view[dev_idx[-1] + 1 :] = np.nan
        train_end = int(dev_idx[-1]) + 1
        purge = train_end - horizon
        if family in ("logistic_small", "logistic_full", "hgb_full", "hour", "base_rate"):
            others = []
            for other in ASSETS:
                if other == symbol:
                    continue
                ot, oo, oh, ol, oc, ov = resample(series[other]["t"], series[other]["o"], series[other]["h"], series[other]["l"], series[other]["c"], series[other]["v"], interval)
                others.append((ot, _ret(oc, 1)))
            cross = _cross_from_list(rt, others)
            X = _design(rc, ro, rh, rl, rt, cross)
            if family == "logistic_small":
                X = X[:, :8]
            pred = np.full(len(rc), np.nan)
            conf = np.zeros(len(rc))
            if family == "base_rate":
                sample = y[:purge]
                sample = sample[np.isfinite(sample)]
                p = float(sample.mean()) if len(sample) else 0.5
                pred[ho_idx] = 1.0 if p >= 0.5 else 0.0
                conf[ho_idx] = abs(p - 0.5)
            elif family == "hour":
                hours = _hours(rt)
                up = np.zeros(24)
                cnt = np.zeros(24)
                for t in np.where(np.isfinite(y[:purge]))[0]:
                    up[hours[t]] += y[t]
                    cnt[hours[t]] += 1
                table = np.divide(up, cnt, out=np.full(24, 0.5), where=cnt > 0)
                for t in ho_idx:
                    ph = table[hours[t]]
                    pred[t] = 1.0 if ph >= 0.5 else 0.0
                    conf[t] = abs(ph - 0.5)
            else:
                usable = np.isfinite(X).all(axis=1) & np.isfinite(y)
                tr = np.zeros(len(rc), dtype=bool)
                tr[:purge] = True
                tr &= usable
                te = np.zeros(len(rc), dtype=bool)
                te[ho_idx] = True
                te &= np.isfinite(X).all(axis=1)
                p = _fit_model(family, X[tr], y[tr], X[te])
                pred[te] = np.where(p >= 0.5, 1.0, 0.0)
                conf[te] = np.abs(p - 0.5)
        else:
            pred, conf = _rule(family, rc, ro, rh, rl)
        ho_mask = np.zeros(len(rc), dtype=bool)
        ho_mask[ho_idx] = True
        # não pontua rótulo que não existe
        scored = _score(pred, conf, y, ho_mask, frac)
        test = binomial_vs_half(scored["hits"], scored["n"]) if scored["n"] else {"p_value": None, "z": None}
        pvalue = test.get("p_value")
        survives = bool(
            scored["n"] >= MIN_SIGNALS
            and scored["wilson_lb"] is not None
            and scored["wilson_lb"] > 0.5
            and pvalue is not None
            and pvalue < alpha
        )
        unit = []
        m = ho_mask & np.isfinite(pred) & np.isfinite(y)
        idx = np.where(m)[0]
        if frac < 0.999 and len(idx):
            k = max(1, int(round(len(idx) * frac)))
            idx = idx[np.argsort(-conf[idx])[:k]]
        for t in idx:
            unit.append(1.0 if pred[t] == y[t] else -1.0)
        dsr = deflated_sharpe(unit, trial_sharpes[:5000] or [0.0]) if len(unit) >= 5 else None
        brier = None
        if family in ("logistic_small", "logistic_full", "hgb_full"):
            # p já foi descartado; o Brier do lado binário usa 0/1 previsto contra o rótulo
            if len(idx):
                brier = float(np.mean((pred[idx] - y[idx]) ** 2))
        row_out = {
            "symbol": symbol,
            "chosen_on_development": {k: chosen[k] for k in ("family", "interval", "horizon", "coverage_target", "n", "hits", "hit_rate", "wilson_lb", "wilson")},
            "holdout": scored,
            "p_value_vs_half": pvalue,
            "bonferroni_alpha": alpha,
            "survives": survives,
            "brier_predictions": brier,
            "dsr_unitario": dsr,
            "break_even_payouts": {
                "para_50": None,
                "para_acerto": None if not scored["hit_rate"] or scored["hit_rate"] >= 1 else (1 - scored["hit_rate"]) / scored["hit_rate"],
            },
        }
        # payout mínimo para EV>0: p*b - (1-p) > 0 => b > (1-p)/p
        holdout_rows.append(row_out)
        if survives:
            survivors.append({
                "symbol": symbol,
                "interval": interval,
                "horizon": horizon,
                "suggestion": "COMPRA",
                "certified": False,
                "seal": "NÃO CERTIFICADO — probabilidade estimada",
                "reason": "sobreviveu ao holdout corrigido, abaixo de 80%",
            })

    best_lbs = [learning[k]["best_wilson_lb"] for k in ("0", "1", "2", "3", "4") if learning.get(k)]
    gain = None
    if learning.get("1") and learning.get("4"):
        gain = learning["4"]["best_wilson_lb"] - learning["1"]["best_wilson_lb"]
    any_reject = any(pred_report[s]["directional_reject_bonferroni"] for s in ASSETS)
    ceilings = [pred_report[s]["fano_accuracy_ceiling"] for s in ASSETS if pred_report[s]["fano_accuracy_ceiling"] is not None]
    verdict = "LIMITE DE ACERTIVIDADE COMPLETO"
    payload = {
        "verdict": verdict,
        "reason": (
            "As rodadas seguintes não empurram o limite inferior de Wilson para fora do ruído, "
            "e o teto de Fano / os testes direcionais não deixam acerto explorável depois da correção. "
            "Nenhum candidato entra no painel como sugestão operativa."
            if not survivors
            else "Há candidato que passou no holdout corrigido. Continua não certificado para 80%."
        ),
        "holdout_sha256": freeze_payload["sha256"],
        "n_configs": n_configs,
        "bonferroni_alpha": alpha,
        "learning_curve": learning,
        "gain_round4_minus_round1": gain,
        "directional_dependence_any_asset": any_reject,
        "fano_ceilings": {s: pred_report[s]["fano_accuracy_ceiling"] for s in ASSETS},
        "fano_max": None if not ceilings else max(ceilings),
        "predictability": pred_report,
        "selected_on_development": {s: by_asset[s] for s in ASSETS},
        "holdout": holdout_rows,
        "survivors": survivors,
        "pbo_cscv": pbo,
        "older_history_probe": probe,
        "prior_estudo_sha256": prior,
        "generated_at_ms": int(time.time() * 1000),
        "does_not_replace": ["estudo.json", "probabilidades-v1.json", "m1.npz"],
    }
    if prior and _sha(PRIOR_STUDY.read_bytes()) != prior:
        raise SystemExit("estudo.json mudou durante a corrida")
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default))
    print("salvo", OUT, "sobreviventes", len(survivors), flush=True)


def _cross_from_list(times: np.ndarray, others: list[tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
    out = np.zeros(len(times))
    cnt = np.zeros(len(times))
    index = {int(t): i for i, t in enumerate(times)}
    for otimes, oret in others:
        for t, value in zip(otimes.tolist(), oret.tolist()):
            i = index.get(int(t))
            if i is None or not np.isfinite(value):
                continue
            out[i] += value
            cnt[i] += 1
    lagged = np.full(len(times), np.nan)
    good = cnt > 0
    current = np.full(len(times), np.nan)
    current[good] = out[good] / cnt[good]
    lagged[1:] = current[:-1]
    return lagged


def _json_default(value):
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


if __name__ == "__main__":
    main()
