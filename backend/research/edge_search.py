"""Busca de edge no OTC da XGlobal. Lista fechada antes da janela nova.

Desenvolvimento: velas anteriores ao holdout já olhado (corte em
holdout-freeze-v1.json). Esse holdout não entra no treino, na escolha nem
na confirmação. A confirmação é só o que veio depois de 11 Dec 2026 15:02
BRT. Não grava artefato, não mexe no modo ao vivo, não usa dado sintético.

Tick histórico do WebSocket não existe no endpoint público de candles.
Microestrutura de tick fica de fora por isso.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from app.features import vertical_labels
from app.limit_stats import pbo_cscv
from app.probability import _fit_pair
from app.safety import ASSETS
from app.stats import deflated_sharpe, sharpe_unit, wilson_interval

ROOT = Path(__file__).resolve().parents[2]
NPZ = ROOT / "backend" / "data" / "m1.npz"
FREEZE = ROOT / "backend" / "artifacts" / "holdout-freeze-v1.json"
OUT_JSON = ROOT / "backend" / "research" / "edge_search_results.json"
OUT_MD = ROOT / "backend" / "research" / "EDGE_SEARCH.md"
PROTECTED = (
    FREEZE,
    ROOT / "backend" / "artifacts" / "probabilidades-v1.json",
    ROOT / "backend" / "artifacts" / "estudo.json",
    ROOT / "backend" / "artifacts" / "limite-v1.json",
    ROOT / "backend" / "artifacts" / "auditoria-dados-v1.json",
)
SP = ZoneInfo("America/Sao_Paulo")
BAR = 60_000
BREAK_EVEN = 1.0 / 1.8  # 55.56% at an assumed 80% payout
MIN_DEV_N = 200
MIN_FRESH_N = 200
REFIT_LOGIT = 480
REFIT_HGB = 1440

# Fechada antes de calcular qualquer métrica da janela nova.
SPECS = [
    {"name": "fade_last_h1", "kind": "rule", "rule": "fade", "horizon": 1},
    {"name": "follow_last_h1", "kind": "rule", "rule": "follow", "horizon": 1},
    {"name": "streak2_h1", "kind": "rule", "rule": "streak", "k": 2, "horizon": 1},
    {"name": "streak3_h1", "kind": "rule", "rule": "streak", "k": 3, "horizon": 1},
    {"name": "streak4_h1", "kind": "rule", "rule": "streak", "k": 4, "horizon": 1},
    {"name": "streak5_h1", "kind": "rule", "rule": "streak", "k": 5, "horizon": 1},
    {"name": "streak3_h5", "kind": "rule", "rule": "streak", "k": 3, "horizon": 5},
    {"name": "range20_h1", "kind": "rule", "rule": "range", "horizon": 1},
    {"name": "range20_h5", "kind": "rule", "rule": "range", "horizon": 5},
    {"name": "wide_fade_h1", "kind": "rule", "rule": "wide_fade", "horizon": 1},
    {"name": "both_down_revert_h1", "kind": "rule", "rule": "cross", "horizon": 1},
]
for horizon in (1, 2, 3, 5, 15):
    for tau in (0.52, 0.55, 0.58):
        SPECS.append({"name": f"logit_h{horizon}_t{tau:.2f}", "kind": "logit", "horizon": horizon, "tau": tau, "interact": False})
for horizon in (1, 5, 15):
    for tau in (0.52, 0.55):
        SPECS.append({"name": f"hgb_h{horizon}_t{tau:.2f}", "kind": "hgb", "horizon": horizon, "tau": tau, "interact": False})
for tau in (0.52, 0.55):
    SPECS.append({"name": f"logit_interact_h1_t{tau:.2f}", "kind": "logit", "horizon": 1, "tau": tau, "interact": True})


def sha256(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def roll(stat: str, values: np.ndarray, window: int) -> np.ndarray:
    out = np.full(len(values), np.nan)
    if len(values) < window:
        return out
    view = np.lib.stride_tricks.sliding_window_view(values, window)
    picked = view.max(axis=1) if stat == "max" else view.min(axis=1) if stat == "min" else view.mean(axis=1)
    out[window - 1 :] = picked
    return out


def signed_streak(ret: np.ndarray) -> np.ndarray:
    sign = np.sign(ret)
    sign[~np.isfinite(ret)] = 0.0
    out = np.zeros(len(ret))
    run = 0.0
    prev = 0.0
    for i, item in enumerate(sign):
        if item == 0:
            run = 0.0
        elif item == prev:
            run += item
        else:
            run = item
        prev = item
        out[i] = run
    return out


def expiry_ok(times: np.ndarray, horizon: int) -> np.ndarray:
    ok = np.zeros(len(times), dtype=bool)
    if horizon <= 0 or len(times) <= horizon:
        return ok
    ok[:-horizon] = (times[horizon:] - times[:-horizon]) == horizon * BAR
    return ok


def sides_from_prob(prob: np.ndarray, tau: float) -> np.ndarray:
    side = np.zeros(len(prob), dtype=np.int8)
    finite = np.isfinite(prob)
    side[finite & (prob >= tau) & (prob >= 1.0 - prob)] = 1
    side[finite & ((1.0 - prob) >= tau) & ((1.0 - prob) > prob)] = -1
    return side


def load_cut() -> tuple[int, int]:
    payload = json.loads(FREEZE.read_text())
    assets = payload["assets"]
    cut = int(assets["BTCUSDT.OTC"]["holdout_first_ms"])
    end = int(assets["BTCUSDT.OTC"]["holdout_last_ms"])
    for symbol in ASSETS:
        if int(assets[symbol]["holdout_first_ms"]) != cut or int(assets[symbol]["holdout_last_ms"]) != end:
            raise SystemExit(f"corte divergente em {symbol}")
    return cut, end


def pack_symbol(npz, symbol: str) -> dict:
    times, open_, high, low, close, volume = (npz[f"{symbol}_{part}"] for part in "tohlcv")
    order = np.argsort(times, kind="mergesort")
    times = times[order].astype(np.int64)
    open_, high, low, close = (arr[order].astype(float) for arr in (open_, high, low, close))
    volume = volume[order].astype(float)
    uniq = np.concatenate([[True], times[1:] != times[:-1]])
    return {
        "times": times[uniq],
        "open": open_[uniq],
        "high": high[uniq],
        "low": low[uniq],
        "close": close[uniq],
        "volume": volume[uniq],
    }


def align_return(times: np.ndarray, leader: dict, lag: int) -> np.ndarray:
    index = {int(ts): i for i, ts in enumerate(leader["times"])}
    out = np.full(len(times), np.nan)
    close = leader["close"]
    for i, ts in enumerate(times):
        j = index.get(int(ts))
        if j is None or j < lag:
            continue
        base = close[j - lag]
        if base > 0:
            out[i] = close[j] / base - 1.0
    return out


def feature_frame(series: dict, leader: dict) -> dict[str, np.ndarray]:
    close = series["close"]
    high = series["high"]
    low = series["low"]
    open_ = series["open"]
    times = series["times"]
    ret = np.full(len(close), np.nan)
    ret[1:] = close[1:] / close[:-1] - 1.0
    columns = {}
    for lag, name in ((1, "ret_1"), (3, "ret_3"), (5, "ret_5"), (10, "ret_10"), (15, "ret_15"), (30, "ret_30"), (60, "ret_60")):
        col = np.full(len(close), np.nan)
        col[lag:] = close[lag:] / close[:-lag] - 1.0
        columns[name] = col
    vol10 = roll("mean", ret * ret, 10)
    vol30 = roll("mean", ret * ret, 30)
    columns["vol_10"] = np.sqrt(np.maximum(vol10, 0.0))
    columns["vol_30"] = np.sqrt(np.maximum(vol30, 0.0))
    columns["vol_ratio"] = columns["vol_10"] / np.maximum(columns["vol_30"], 1e-8)
    span = roll("max", high, 20) - roll("min", low, 20)
    columns["range_pos"] = (close - roll("min", low, 20)) / np.maximum(span, 1e-12)
    bar = np.maximum(high - low, 1e-12)
    columns["body"] = (close - open_) / bar
    columns["upper_wick"] = (high - np.maximum(open_, close)) / bar
    columns["lower_wick"] = (np.minimum(open_, close) - low) / bar
    columns["streak"] = signed_streak(ret)
    stamps = [datetime.fromtimestamp(int(ts) / 1000, SP) for ts in times]
    hour = np.array([item.hour + item.minute / 60.0 for item in stamps])
    dow = np.array([item.weekday() for item in stamps], dtype=float)
    columns["hour_sin"] = np.sin(2 * np.pi * hour / 24.0)
    columns["hour_cos"] = np.cos(2 * np.pi * hour / 24.0)
    columns["dow_sin"] = np.sin(2 * np.pi * dow / 7.0)
    columns["dow_cos"] = np.cos(2 * np.pi * dow / 7.0)
    columns["lead_ret_1"] = align_return(times, leader, 1)
    columns["lead_ret_5"] = align_return(times, leader, 5)
    columns["ret"] = ret
    columns["bar_range"] = (high - low) / np.maximum(close, 1e-12)
    return columns


BASE_COLUMNS = (
    "ret_1", "ret_3", "ret_5", "ret_10", "ret_15", "ret_30", "ret_60",
    "vol_10", "vol_30", "vol_ratio", "range_pos", "body", "upper_wick", "lower_wick",
    "streak", "hour_sin", "hour_cos", "dow_sin", "dow_cos", "lead_ret_1", "lead_ret_5",
)


def matrix_of(frame: dict, interact: bool) -> np.ndarray:
    cols = [frame[name] for name in BASE_COLUMNS]
    if interact:
        cols.extend([
            frame["ret_1"] * frame["vol_30"],
            frame["ret_1"] * frame["lead_ret_1"],
            frame["range_pos"] * frame["ret_1"],
        ])
    return np.column_stack(cols)


def rule_side(frame: dict, spec: dict) -> np.ndarray:
    ret = frame["ret"]
    side = np.zeros(len(ret), dtype=np.int8)
    name = spec["rule"]
    if name == "fade":
        side[np.isfinite(ret) & (ret < 0)] = 1
        side[np.isfinite(ret) & (ret > 0)] = -1
    elif name == "follow":
        side[np.isfinite(ret) & (ret > 0)] = 1
        side[np.isfinite(ret) & (ret < 0)] = -1
    elif name == "streak":
        streak = frame["streak"]
        k = int(spec["k"])
        side[streak <= -k] = 1
        side[streak >= k] = -1
    elif name == "range":
        pos = frame["range_pos"]
        side[np.isfinite(pos) & (pos <= 0.20)] = 1
        side[np.isfinite(pos) & (pos >= 0.80)] = -1
    elif name == "wide_fade":
        prior = np.roll(roll("mean", frame["bar_range"], 20), 1)
        prior[0] = np.nan
        wide = np.isfinite(prior) & (frame["bar_range"] > 1.5 * prior) & np.isfinite(ret)
        side[wide & (ret < 0)] = 1
        side[wide & (ret > 0)] = -1
    elif name == "cross":
        both_down = np.isfinite(ret) & np.isfinite(frame["lead_ret_1"]) & (ret < 0) & (frame["lead_ret_1"] < 0)
        both_up = np.isfinite(ret) & np.isfinite(frame["lead_ret_1"]) & (ret > 0) & (frame["lead_ret_1"] > 0)
        side[both_down] = 1
        side[both_up] = -1
    return side


def make_apply(kind: str, x: np.ndarray, y: np.ndarray, train: np.ndarray, cal: np.ndarray):
    y_train = y[train]
    if len(np.unique(y_train[np.isfinite(y_train)])) < 2 or len(cal) < 20:
        return None
    if kind == "logit":
        return _fit_pair(x[train], y[train], x[cal], y[cal], "platt")
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression

    model = HistGradientBoostingClassifier(
        max_iter=40, max_depth=3, learning_rate=0.05, min_samples_leaf=40,
        l2_regularization=1.0, random_state=0,
    )
    model.fit(x[train], y[train].astype(int))
    raw_cal = model.predict_proba(x[cal])[:, 1]
    if len(np.unique(y[cal])) < 2:
        def apply_raw(rows):
            return model.predict_proba(rows)[:, 1]
        return apply_raw
    platt = LogisticRegression(max_iter=200, alpha=1.0)
    platt.fit(raw_cal.reshape(-1, 1), y[cal].astype(int))

    def apply(rows):
        raw = model.predict_proba(rows)[:, 1].reshape(-1, 1)
        return platt.predict_proba(raw)[:, 1]

    return apply


def walk_prob(x: np.ndarray, y: np.ndarray, times: np.ndarray, horizon: int, kind: str, cut: int, end: int) -> np.ndarray:
    n = len(times)
    prob = np.full(n, np.nan)
    refit = REFIT_LOGIT if kind == "logit" else REFIT_HGB
    start = 800
    while start < n:
        if cut <= int(times[start]) <= end:
            nxt = np.flatnonzero(times > end)
            if len(nxt) == 0:
                break
            start = int(nxt[0])
            continue
        stop = min(start + refit, n)
        finite = np.isfinite(y) & np.isfinite(x).all(axis=1)
        train_mask = finite & (times < cut) & ((times + horizon * BAR) < cut)
        if start < cut:
            train_mask &= (np.arange(n) + horizon < start)
        idx = np.flatnonzero(train_mask)
        if len(idx) >= 250:
            split = int(len(idx) * 0.85)
            train, cal = idx[:split], idx[split:]
            if len(cal) < 30:
                cal = idx[-30:]
                train = idx[:-30]
            apply = make_apply(kind, x, y, train, cal)
            sl = np.arange(start, stop)
            sl = sl[np.isfinite(x[sl]).all(axis=1)]
            if start < cut:
                sl = sl[times[sl] < cut]
            else:
                sl = sl[times[sl] > end]
            if apply is not None and len(sl):
                prob[sl] = apply(x[sl])
        start = stop
    return prob


def collect(times, close, side, horizon: int, cut: int, end: int, mode: str) -> list[dict]:
    ok = expiry_ok(times, horizon)
    idx = np.flatnonzero(ok & (side != 0))
    if len(idx) == 0:
        return []
    entry = times[idx]
    exit_ = times[idx + horizon]
    if mode == "dev":
        keep = (entry < cut) & (exit_ < cut)
    else:
        keep = entry > end
    idx = idx[keep]
    if len(idx) == 0:
        return []
    diff = close[idx + horizon] - close[idx]
    chosen = side[idx]
    won = np.full(len(idx), np.nan)
    up = diff > 0
    down = diff < 0
    won[(chosen == 1) & up] = 1.0
    won[(chosen == 1) & down] = 0.0
    won[(chosen == -1) & down] = 1.0
    won[(chosen == -1) & up] = 0.0
    return [
        {"entry_ms": int(entry_ms), "won": None if not np.isfinite(flag) else bool(flag)}
        for entry_ms, flag in zip(times[idx], won)
    ]


def summarize(trades: list[dict]) -> dict:
    decisive = [t for t in trades if t["won"] is not None]
    wins = sum(1 for t in decisive if t["won"])
    n = len(decisive)
    interval = wilson_interval(wins, n) if n else None
    pnls = []
    for trade in trades:
        if trade["won"] is None:
            pnls.append(0.0)
        elif trade["won"]:
            pnls.append(0.80)
        else:
            pnls.append(-1.0)
    return {
        "trades": len(trades),
        "decisive": n,
        "ties": len(trades) - n,
        "wins": wins,
        "win_rate": None if n == 0 else wins / n,
        "wilson95": None if interval is None else [interval[0], interval[1]],
        "ev80": None if not pnls else float(np.mean(pnls)),
        "above_breakeven_lb": bool(interval and interval[0] > BREAK_EVEN and n >= MIN_FRESH_N),
    }


def n_for_lower_bound(true_p: float, target: float = BREAK_EVEN) -> int | None:
    if true_p <= target:
        return None
    lo, hi, ans = 30, 2_000_000, None
    while lo <= hi:
        n = (lo + hi) // 2
        wins = int(round(true_p * n))
        interval = wilson_interval(wins, n)
        if interval and interval[0] > target:
            ans = n
            hi = n - 1
        else:
            lo = n + 1
    return ans


def fmt_pct(value) -> str:
    if value is None:
        return "—"
    return f"{100 * value:.2f}%"


def fmt_ci(interval) -> str:
    if not interval:
        return "— (no trades)"
    return f"{fmt_pct(interval[0])} to {fmt_pct(interval[1])}"


def write_report(result: dict) -> None:
    best = result["best"]
    lines = [
        "# Edge search after the frozen holdout",
        "",
        "The candidate list was fixed in `edge_search.py` before any fresh-window win rate was computed. Development is every real 1-minute bar before the existing holdout. That holdout was not used to train, to choose, or to confirm. Confirmation is only candles after 11 Dec 2026 15:02 BRT.",
        "",
        "Tick history is not on the public candles endpoint, so there is no microstructure from the live socket.",
        "",
        f"Fresh window: {result['fresh_first_iso']} to {result['fresh_last_iso']} ({result['fresh_minutes']} minutes).",
        "",
        "## What was tried",
        "",
        "Rules: fade the last bar, follow the last bar, streaks of 2/3/4/5, a 3-streak with a 5-minute expiry, position in the 20-bar range, fade only wide bars, and a both-down / both-up cross-asset reversal versus BTC (ETH for BTC).",
        "Models, walk-forward, labels purged by the expiry: L2 logistic and a small gradient booster on multi-timeframe returns, volatility, range position, wick/body, São Paulo hour and weekday, streak, and the leader's last 1- and 5-minute return. A logistic with three interactions. Expiries 1, 2, 3, 5 and 15 minutes. A trade is taken only when predicted P(up) is outside 0.52, 0.55 or 0.58.",
        f"{result['n_specs']} specs. Choice rule, fixed beforehand: highest Wilson lower bound on development, with at least {MIN_DEV_N} decisive trades.",
        "",
        "## Best candidate",
        "",
        f"**{best['name']}**",
        "",
        f"- Development: {best['dev']['decisive']} decisive trades, win rate {fmt_pct(best['dev']['win_rate'])}, Wilson 95% {fmt_ci(best['dev']['wilson95'])}, EV at 80% payout {best['dev']['ev80']:.4f} US$ per trade." if best["dev"]["ev80"] is not None else f"- Development: {best['dev']['decisive']} trades.",
        f"- Fresh window: {best['fresh']['decisive']} decisive trades, win rate {fmt_pct(best['fresh']['win_rate'])}, Wilson 95% {fmt_ci(best['fresh']['wilson95'])}, EV at 80% payout {best['fresh']['ev80'] if best['fresh']['ev80'] is None else round(best['fresh']['ev80'], 4)}.",
        f"- PBO on development blocks: {result['pbo'].get('pbo')}. Deflated Sharpe of the fresh result, using the {result['n_specs']} development Sharpes as the trial set: {result['dsr']['dsr']:.3f}.",
        "",
        "## Verdict",
        "",
        result["verdict"],
        "",
        "## How much data a real edge would need",
        "",
        "Wilson lower bound above 55.56%, if the true win rate were exactly the value below and the observed rate matched it:",
        "",
    ]
    for row in result["sample_size"]:
        lines.append(f"- True win rate {fmt_pct(row['true_p'])}: about {row['n']} decisive trades.")
    lines += [
        "",
        f"This fresh window can produce at most about {result['max_fresh_trades']} one-minute decisions across 10 assets. That is enough to notice a win rate near 60%, and too short to certify a 56% edge.",
        "",
        "No stake increase, martingale, or Kelly. Nothing here was applied to the live app.",
        "",
    ]
    OUT_MD.write_text("\n".join(lines))


async def extend_npz() -> None:
    if not NPZ.exists():
        raise SystemExit(f"missing {NPZ}")
    stored = np.load(NPZ)
    last = max(int(stored[f"{symbol}_t"][-1]) for symbol in ASSETS)
    now = int(time.time() * 1000)
    if now - last < 3 * BAR:
        return
    import httpx
    from research.download import _pages

    arrays = {key: stored[key] for key in stored.files}
    async with httpx.AsyncClient(headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}) as client:
        for symbol in ASSETS:
            rows = await _pages(client, symbol, last + BAR, now)
            if not rows:
                continue
            old_t = arrays[f"{symbol}_t"]
            merged = {int(ts): i for i, ts in enumerate(old_t)}
            extra = [c for c in rows if int(c.open_time_ms) not in merged]
            if not extra:
                continue
            extra.sort(key=lambda c: c.open_time_ms)
            arrays[f"{symbol}_t"] = np.concatenate([old_t, np.array([c.open_time_ms for c in extra], dtype=np.int64)])
            for part, attr in (("o", "open"), ("h", "high"), ("l", "low"), ("c", "close"), ("v", "volume")):
                key = f"{symbol}_{part}"
                arrays[key] = np.concatenate([arrays[key], np.array([getattr(c, attr) for c in extra], dtype=np.float64)])
            print(f"tail {symbol} +{len(extra)}", flush=True)
    np.savez_compressed(NPZ, **arrays)


def main() -> None:
    print("PRE-REGISTERED SPECS", len(SPECS), flush=True)
    for spec in SPECS:
        print(" -", spec["name"], flush=True)
    before = {str(path): sha256(path) for path in PROTECTED}
    try:
        asyncio.run(extend_npz())
    except OSError:
        raise
    except Exception as exc:
        print(f"tail not extended: {type(exc).__name__}", flush=True)
    cut, end = load_cut()
    npz = np.load(NPZ)
    series = {symbol: pack_symbol(npz, symbol) for symbol in ASSETS}
    leaders = {}
    for symbol in ASSETS:
        leaders[symbol] = series["ETHUSDT.OTC"] if symbol == "BTCUSDT.OTC" else series["BTCUSDT.OTC"]
    frames = {symbol: feature_frame(series[symbol], leaders[symbol]) for symbol in ASSETS}
    fresh_times = []
    for symbol in ASSETS:
        times = series[symbol]["times"]
        fresh_times.append(times[times > end])
    fresh_count = int(sum(len(item) for item in fresh_times))
    fresh_first = int(min(item[0] for item in fresh_times if len(item)))
    fresh_last = int(max(item[-1] for item in fresh_times if len(item)))

    dev_rows: dict[str, list[dict]] = {spec["name"]: [] for spec in SPECS}
    model_cache: dict[tuple, np.ndarray] = {}

    def model_side(symbol: str, spec: dict) -> np.ndarray:
        key = (symbol, spec["kind"], spec["horizon"], bool(spec.get("interact")))
        if key not in model_cache:
            frame = frames[symbol]
            x = matrix_of(frame, bool(spec.get("interact")))
            y = vertical_labels(series[symbol]["close"], spec["horizon"])
            model_cache[key] = walk_prob(x, y, series[symbol]["times"], spec["horizon"], spec["kind"], cut, end)
            print(" fit", symbol, spec["kind"], "h", spec["horizon"], "interact", bool(spec.get("interact")), flush=True)
        prob = model_cache[key]
        return sides_from_prob(prob, float(spec["tau"]))

    print("scoring development", flush=True)
    for spec in SPECS:
        pooled = []
        for symbol in ASSETS:
            frame = frames[symbol]
            data = series[symbol]
            side = rule_side(frame, spec) if spec["kind"] == "rule" else model_side(symbol, spec)
            pooled.extend(collect(data["times"], data["close"], side, spec["horizon"], cut, end, "dev"))
        dev_rows[spec["name"]] = pooled
        stats = summarize(pooled)
        print(f" dev {spec['name']} n={stats['decisive']} wr={stats['win_rate']}", flush=True)

    ranked = []
    for spec in SPECS:
        stats = summarize(dev_rows[spec["name"]])
        if stats["decisive"] < MIN_DEV_N or stats["wilson95"] is None:
            continue
        ranked.append((stats["wilson95"][0], stats["ev80"] or -1e9, spec["name"]))
    if not ranked:
        raise SystemExit("nenhum spec atingiu o mínimo de trades no desenvolvimento")
    ranked.sort(reverse=True)
    winner_name = ranked[0][2]
    print("WINNER", winner_name, flush=True)

    print("scoring fresh window", flush=True)
    fresh_rows: dict[str, list[dict]] = {}
    for spec in SPECS:
        pooled = []
        for symbol in ASSETS:
            frame = frames[symbol]
            data = series[symbol]
            side = rule_side(frame, spec) if spec["kind"] == "rule" else model_side(symbol, spec)
            pooled.extend(collect(data["times"], data["close"], side, spec["horizon"], cut, end, "fresh"))
        fresh_rows[spec["name"]] = pooled

    trial_sharpes = [sharpe_unit([1.0 if t["won"] else -1.0 for t in dev_rows[spec["name"]] if t["won"] is not None])["sharpe"] for spec in SPECS]
    fresh_units = [1.0 if t["won"] else -1.0 for t in fresh_rows[winner_name] if t["won"] is not None]
    dsr = deflated_sharpe(fresh_units, trial_sharpes)
    first = min(int(series[symbol]["times"][0]) for symbol in ASSETS)
    block = np.full((8, len(SPECS)), np.nan)
    edges = np.linspace(first, cut, 9)
    for col, spec in enumerate(SPECS):
        for b in range(8):
            chunk = [t for t in dev_rows[spec["name"]] if edges[b] <= t["entry_ms"] < edges[b + 1] and t["won"] is not None]
            if len(chunk) >= 5:
                block[b, col] = sum(1 for t in chunk if t["won"]) / len(chunk)
    pbo = pbo_cscv(block)
    best_dev = summarize(dev_rows[winner_name])
    best_fresh = summarize(fresh_rows[winner_name])
    cleared = [
        spec["name"]
        for spec in SPECS
        if summarize(fresh_rows[spec["name"]])["above_breakeven_lb"]
    ]
    passed = bool(best_fresh["above_breakeven_lb"] and dsr["dsr"] >= 0.95)
    if passed:
        verdict = (
            f"{winner_name} clears the bar on the fresh window: Wilson lower bound above {BREAK_EVEN:.2%} "
            f"with at least {MIN_FRESH_N} trades, and the deflated Sharpe stays high after {len(SPECS)} trials. "
            "The app change would be paper-only: replace the current probability gate with this spec, "
            "fixed $1 stake, and the same AGUARDAR skip. It was not applied."
        )
    else:
        verdict = (
            f"Nothing clears break-even. The development winner was {winner_name}. "
            f"On the fresh window its Wilson interval is {fmt_ci(best_fresh['wilson95'])} "
            f"on {best_fresh['decisive']} trades. "
            + (
                "Some other pre-registered spec has a fresh Wilson lower bound above 55.56%: "
                + ", ".join(cleared)
                + ". That still has to survive the deflated Sharpe of the whole list, and the pre-chosen winner did not pass."
                if cleared
                else "No pre-registered spec has a fresh Wilson lower bound above 55.56% with at least 200 trades."
            )
        )
    result = {
        "cut_ms": cut,
        "end_ms": end,
        "fresh_first_iso": datetime.fromtimestamp(fresh_first / 1000, SP).isoformat(),
        "fresh_last_iso": datetime.fromtimestamp(fresh_last / 1000, SP).isoformat(),
        "fresh_minutes": int(round((fresh_last - end) / BAR)),
        "max_fresh_trades": fresh_count,
        "n_specs": len(SPECS),
        "specs": [spec["name"] for spec in SPECS],
        "best": {"name": winner_name, "dev": best_dev, "fresh": best_fresh},
        "pbo": pbo,
        "dsr": dsr,
        "cleared_fresh_lb": cleared,
        "passed": passed,
        "verdict": verdict,
        "sample_size": [
            {"true_p": p, "n": n_for_lower_bound(p)}
            for p in (0.56, 0.57, 0.58, 0.60, 0.62)
        ],
        "table": [
            {
                "name": spec["name"],
                "dev": summarize(dev_rows[spec["name"]]),
                "fresh": summarize(fresh_rows[spec["name"]]),
            }
            for spec in SPECS
        ],
    }
    after = {str(path): sha256(path) for path in PROTECTED}
    if after != before:
        raise SystemExit("artefato protegido mudou")
    OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    write_report(result)
    print(json.dumps({
        "winner": winner_name,
        "dev_wr": best_dev["win_rate"],
        "dev_ci": best_dev["wilson95"],
        "fresh_n": best_fresh["decisive"],
        "fresh_wr": best_fresh["win_rate"],
        "fresh_ci": best_fresh["wilson95"],
        "pbo": pbo.get("pbo"),
        "dsr": dsr["dsr"],
        "passed": passed,
        "cleared": cleared,
    }, indent=2))


if __name__ == "__main__":
    main()
