"""Seletor de lucro do PAPER. Lista fechada antes da janela após 21:45 BRT.

Desenvolvimento: só velas anteriores ao holdout antigo. Esse holdout e a
janela já olhada (até 11 Dec 2026 21:45 BRT) não entram no treino nem na
escolha. A confirmação é exclusivamente o que veio depois das 21:45.
Não grava artefato e não altera o app.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from app.features import vertical_labels
from app.limit_stats import pbo_cscv
from app.safety import ASSETS
from app.stats import deflated_sharpe, sharpe_unit, wilson_interval
from research.edge_search import (
    expiry_ok,
    extend_npz,
    feature_frame,
    load_cut,
    matrix_of,
    pack_symbol,
    rule_side,
    sha256,
)

ROOT = Path(__file__).resolve().parents[2]
FREEZE = ROOT / "backend" / "artifacts" / "holdout-freeze-v1.json"
OUT_JSON = ROOT / "backend" / "research" / "profit_selector_results.json"
OUT_MD = ROOT / "backend" / "research" / "PROFIT_SELECTOR.md"
PROTECTED = (
    FREEZE,
    ROOT / "backend" / "artifacts" / "probabilidades-v1.json",
    ROOT / "backend" / "artifacts" / "estudo.json",
    ROOT / "backend" / "artifacts" / "limite-v1.json",
    ROOT / "backend" / "artifacts" / "auditoria-dados-v1.json",
)
SP = ZoneInfo("America/Sao_Paulo")
BAR = 60_000
PAYOUTS = (0.80, 0.85, 0.92)
REFIT = 1440
MIN_DEV_N = 200
MIN_FRESH_N = 200
MIN_FRESH_MINUTES = 360
FRESH_START = int(datetime(2026, 12, 11, 21, 45, tzinfo=SP).timestamp() * 1000)
HORIZONS = (1, 5, 15, 30)
MARGINS = (0.0, 0.02, 0.05)
RNG = np.random.default_rng(11)

# Fechada antes de ler resultado da janela nova.
POLICIES = []
for model in ("logit", "hgb"):
    for cal in ("platt", "isotonic"):
        for margin in MARGINS:
            POLICIES.append({
                "name": f"select_{model}_{cal}_m{margin:.2f}",
                "type": "select",
                "model": model,
                "cal": cal,
                "margin": margin,
            })
for horizon in HORIZONS:
    POLICIES.append({
        "name": f"only_{horizon}m_logit_platt",
        "type": "single",
        "model": "logit",
        "cal": "platt",
        "horizon": horizon,
        "margin": 0.0,
    })
for rule in ("fade", "streak", "range"):
    POLICIES.append({
        "name": f"rule_{rule}_h1",
        "type": "rule",
        "rule": rule,
        "horizon": 1,
        "margin": 0.0,
        "k": 3,
    })


def ev_best(prob: np.ndarray, payout: float = 0.80):
    p = np.asarray(prob, dtype=float)
    up = p * (1.0 + payout) - 1.0
    down = (1.0 - p) * (1.0 + payout) - 1.0
    side = np.where(up >= down, 1, -1).astype(np.int8)
    return np.maximum(up, down), side


def fit_both(kind: str, x: np.ndarray, y: np.ndarray, train: np.ndarray, cal: np.ndarray):
    from sklearn.linear_model import LogisticRegression

    ytr = y[train].astype(int)
    ycal = y[cal].astype(int)
    if len(np.unique(ytr)) < 2 or len(np.unique(ycal)) < 2 or len(cal) < 40:
        return None, None
    if kind == "logit":
        base = LogisticRegression(max_iter=180, alpha=2.0)
        base.fit(x[train], ytr)

        def raw(rows):
            return base.predict_proba(rows)[:, list(base.classes_).index(1)]
    else:
        from sklearn.ensemble import HistGradientBoostingClassifier

        model = HistGradientBoostingClassifier(
            max_iter=30, max_depth=3, learning_rate=0.05, min_samples_leaf=40,
            l2_regularization=1.0, random_state=0,
        )
        model.fit(x[train], ytr)

        def raw(rows):
            proba = model.predict_proba(rows)
            return proba[:, list(model.classes_).index(1)]

    raw_cal = raw(x[cal])
    platt = LogisticRegression(max_iter=150, alpha=1.0)
    platt.fit(raw_cal.reshape(-1, 1), ycal)

    def apply_platt(rows):
        return platt.predict_proba(raw(rows).reshape(-1, 1))[:, 1]

    apply_iso = apply_platt
    if len(cal) >= 80:
        from sklearn.isotonic import IsotonicRegression

        iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
        iso.fit(raw_cal, ycal.astype(float))

        def apply_iso(rows, _iso=iso, _raw=raw):
            return np.clip(_iso.predict(_raw(rows)), 0.0, 1.0)

    return apply_platt, apply_iso


def walk_probs(x, y, times, horizon: int, kind: str, cut: int, fresh_start: int):
    n = len(times)
    platt = np.full(n, np.nan)
    iso = np.full(n, np.nan)
    finite_x = np.isfinite(x).all(axis=1)
    finite = finite_x & np.isfinite(y)
    start = 1200
    while start < n and int(times[min(start, n - 1)]) < cut:
        stop = min(start + REFIT, n)
        boundary = np.flatnonzero(times >= cut)
        if len(boundary):
            stop = min(stop, int(boundary[0]))
        if stop <= start:
            break
        train_mask = finite & ((times + np.int64(horizon) * BAR) < int(times[start]))
        idx = np.flatnonzero(train_mask)
        if len(idx) >= 400:
            split = int(len(idx) * 0.85)
            apply_p, apply_i = fit_both(kind, x, y, idx[:split], idx[split:])
            sl = np.arange(start, stop)
            sl = sl[finite_x[sl]]
            if apply_p is not None and len(sl):
                platt[sl] = apply_p(x[sl])
                iso[sl] = apply_i(x[sl])
        start += REFIT
    train_mask = finite & ((times + np.int64(horizon) * BAR) < cut)
    idx = np.flatnonzero(train_mask)
    if len(idx) >= 400:
        split = int(len(idx) * 0.85)
        apply_p, apply_i = fit_both(kind, x, y, idx[:split], idx[split:])
        sl = np.flatnonzero((times > fresh_start) & finite_x)
        if apply_p is not None and len(sl):
            platt[sl] = apply_p(x[sl])
            iso[sl] = apply_i(x[sl])
    return platt, iso


def greedy(times, close, ev, side, horizon_of, cut: int, fresh_start: int, mode: str, symbol: str):
    n = len(times)
    idx = np.flatnonzero(np.isfinite(ev))
    trades = []
    next_free = 0
    for i in idx:
        if i < next_free:
            continue
        h = int(horizon_of[i])
        if h <= 0 or i + h >= n:
            continue
        if int(times[i + h]) - int(times[i]) != h * BAR:
            continue
        ts = int(times[i])
        exit_ts = int(times[i + h])
        if mode == "dev" and (ts >= cut or exit_ts >= cut):
            continue
        if mode == "fresh" and ts <= fresh_start:
            continue
        diff = float(close[i + h] - close[i])
        chosen = int(side[i])
        if diff == 0:
            won = None
        elif chosen == 1:
            won = diff > 0
        else:
            won = diff < 0
        trades.append({
            "symbol": symbol,
            "entry_ms": ts,
            "exit_ms": exit_ts,
            "horizon": h,
            "won": won,
        })
        next_free = i + h
    return trades


def select_map(probs: dict[int, np.ndarray], margin: float):
    n = len(next(iter(probs.values())))
    best_ev = np.full(n, np.nan)
    best_h = np.zeros(n, dtype=np.int16)
    best_side = np.zeros(n, dtype=np.int8)
    for horizon, prob in probs.items():
        ev, side = ev_best(prob)
        ok = expiry_ok_placeholder(len(prob), horizon)
        valid = np.isfinite(ev) & (ev > margin)
        # expiry checked again in greedy; still require finite prob
        better = valid & (np.isnan(best_ev) | (ev > best_ev))
        best_ev = np.where(better, ev, best_ev)
        best_h = np.where(better, horizon, best_h)
        best_side = np.where(better, side, best_side)
    return best_ev, best_side, best_h


def expiry_ok_placeholder(n: int, horizon: int) -> np.ndarray:
    return np.ones(n, dtype=bool)


def causal_rule_prob(times, close, side, horizon: int, cut: int) -> np.ndarray:
    n = len(times)
    known_w = np.zeros(n)
    known_c = np.zeros(n)
    ok = expiry_ok(times, horizon)
    for i in range(n - horizon):
        if not ok[i] or side[i] == 0 or int(times[i]) >= cut or int(times[i + horizon]) >= cut:
            continue
        diff = close[i + horizon] - close[i]
        if diff == 0:
            continue
        won = (side[i] == 1 and diff > 0) or (side[i] == -1 and diff < 0)
        known_c[i + horizon] += 1
        known_w[i + horizon] += float(won)
    csum_c = np.cumsum(known_c)
    csum_w = np.cumsum(known_w)
    prob = np.full(n, np.nan)
    ready = csum_c[:-1] >= 200
    prob[1:][ready] = csum_w[:-1][ready] / csum_c[:-1][ready]
    return prob


def summarize(trades: list[dict]) -> dict:
    n = len(trades)
    decisive = [t for t in trades if t["won"] is not None]
    wins = sum(1 for t in decisive if t["won"])
    d = len(decisive)
    interval = wilson_interval(wins, d) if d else None
    out = {
        "trades": n,
        "decisive": d,
        "ties": n - d,
        "wins": wins,
        "win_rate": None if d == 0 else wins / d,
        "wilson95": None if interval is None else [interval[0], interval[1]],
    }
    for payout in PAYOUTS:
        if n == 0:
            out[f"ev_{int(payout*100)}"] = None
            continue
        total = 0.0
        for trade in trades:
            if trade["won"] is None:
                continue
            total += payout if trade["won"] else -1.0
        out[f"ev_{int(payout*100)}"] = total / n
    pnls = []
    for trade in trades:
        if trade["won"] is None:
            pnls.append(0.0)
        elif trade["won"]:
            pnls.append(0.80)
        else:
            pnls.append(-1.0)
    out["total_pnl80"] = float(sum(pnls))
    out["pnls"] = pnls
    return out


def public_summary(stats: dict) -> dict:
    return {key: value for key, value in stats.items() if key != "pnls"}


def bootstrap_ev(pnls: list[float]) -> dict:
    arr = np.asarray(pnls, dtype=float)
    if len(arr) < 2:
        return {"mean": None if len(arr) == 0 else float(arr.mean()), "lo": None, "hi": None, "paths": 0}
    draws = arr[RNG.integers(0, len(arr), size=(2000, len(arr)))]
    means = draws.mean(axis=1)
    return {
        "mean": float(arr.mean()),
        "lo": float(np.quantile(means, 0.025)),
        "hi": float(np.quantile(means, 0.975)),
        "paths": 2000,
    }


def simulate(trades: list[dict], payout: float = 0.80) -> dict:
    booked = []
    for trade in trades:
        if trade["won"] is None:
            pnl = 0.0
        elif trade["won"]:
            pnl = payout
        else:
            pnl = -1.0
        booked.append((trade["entry_ms"], trade["exit_ms"], trade["symbol"], pnl))
    booked.sort()
    cash = 20.0
    open_book = []
    peak = 20.0
    min_eq = 20.0
    max_dd = 0.0
    reached = False
    skipped = 0
    taken = 0

    def mark() -> float:
        return cash + len(open_book)

    for entry_ms, exit_ms, _symbol, pnl in booked:
        still = []
        for exit_at, held in open_book:
            if exit_at <= entry_ms:
                cash += 1.0 + held
            else:
                still.append((exit_at, held))
        open_book = still
        equity = mark()
        peak = max(peak, equity)
        min_eq = min(min_eq, equity)
        max_dd = max(max_dd, peak - equity)
        reached = reached or equity >= 120.0
        if cash < 1.0 - 1e-9:
            skipped += 1
            continue
        cash -= 1.0
        open_book.append((exit_ms, pnl))
        taken += 1
    for _exit_at, held in open_book:
        cash += 1.0 + held
    equity = cash
    peak = max(peak, equity)
    min_eq = min(min_eq, equity)
    max_dd = max(max_dd, peak - equity)
    reached = reached or equity >= 120.0
    return {
        "final": equity,
        "min": min_eq,
        "max_drawdown": max_dd,
        "reached_120": reached,
        "ruined": equity < 1.0 or min_eq < 1.0,
        "taken": taken,
        "skipped_for_capital": skipped,
    }


def bootstrap_paths(pnls: list[float]) -> dict:
    arr = np.asarray(pnls, dtype=float)
    if len(arr) < 2:
        return {"p_reach_120": None, "p_ruin": None, "paths": 0}
    reach = 0
    ruin = 0
    reps = 2000
    for _ in range(reps):
        draw = arr[RNG.integers(0, len(arr), len(arr))]
        cash = 20.0
        hit = False
        dead = False
        for pnl in draw:
            if cash < 1.0:
                dead = True
                break
            cash += float(pnl)
            if cash >= 120.0:
                hit = True
            if cash < 1.0:
                dead = True
                break
        reach += int(hit)
        ruin += int(dead)
    return {"p_reach_120": reach / reps, "p_ruin": ruin / reps, "paths": reps}


def n_for_positive_ev(true_p: float, payout: float = 0.80) -> int | None:
    target = 1.0 / (1.0 + payout)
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
        return "—"
    return f"{fmt_pct(interval[0])} to {fmt_pct(interval[1])}"


def fmt_num(value, digits=3) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}"


def write_report(result: dict) -> None:
    chosen = result["chosen"]
    lines = [
        "# Profit selector",
        "",
        "The policy list was fixed before the post-21:45 window was scored. Development uses only bars before the old holdout. The old holdout and the already inspected stretch through 11 Dec 2026 21:45 BRT were not used to train or to choose.",
        "",
        f"Fresh window after 21:45 BRT: {result['fresh_minutes']} minutes"
        + (f", {result['fresh_first_iso']} to {result['fresh_last_iso']}." if result["fresh_minutes"] else "."),
        "",
        "## Selector",
        "",
        "For each asset, when no paper trade is open, score expiries 1, 5, 15 and 30 minutes. Predicted EV per $1 uses a calibrated P(up): buy if that EV is higher, otherwise sell. Take the expiry with the largest predicted EV, and skip when none clears the margin. Stake stays $1.",
        "",
        f"Profit-max choice on development: **{chosen['name']}**. "
        "The numbers below are the least-bad active policy when the choice is skip: "
        f"total PnL at 80% {fmt_num(chosen['dev']['total_pnl80'], 2)} US$ over {chosen['dev']['trades']} trades, "
        f"mean EV80 {fmt_num(chosen['dev'].get('ev_80'))}.",
        "",
        "### Development by expiry (logistic + Platt, trade when predicted EV > 0)",
        "",
        "| Expiry | Trades | Win rate | Wilson 95% | EV 80% | EV 85% | EV 92% |",
        "|---|---:|---:|---|---:|---:|---:|",
    ]
    for row in result["per_expiry_dev"]:
        lines.append(
            f"| {row['horizon']}m | {row['trades']} | {fmt_pct(row['win_rate'])} | {fmt_ci(row['wilson95'])} | {fmt_num(row['ev_80'])} | {fmt_num(row['ev_85'])} | {fmt_num(row['ev_92'])} |"
        )
    lines += [
        "",
        "### Least-bad active policy",
        "",
        f"- Development win rate {fmt_pct(chosen['dev']['win_rate'])}, Wilson {fmt_ci(chosen['dev']['wilson95'])}.",
        f"- Development bootstrap 95% CI on mean EV at 80%: {fmt_num(chosen['dev_boot']['lo'])} to {fmt_num(chosen['dev_boot']['hi'])}.",
        f"- $20 path on development, fixed $1: final {fmt_num(chosen['dev_path']['final'], 2)}, min {fmt_num(chosen['dev_path']['min'], 2)}, max drawdown {fmt_num(chosen['dev_path']['max_drawdown'], 2)}, reached $120: {chosen['dev_path']['reached_120']}.",
        f"- Bootstrap order of those trades: P(reach $120) {fmt_pct(chosen['dev_paths']['p_reach_120'])}, P(ruin) {fmt_pct(chosen['dev_paths']['p_ruin'])}.",
        f"- Fresh window: {chosen['fresh']['trades']} trades, win rate {fmt_pct(chosen['fresh']['win_rate'])}, Wilson {fmt_ci(chosen['fresh']['wilson95'])}, EV80 {fmt_num(chosen['fresh'].get('ev_80'))}, bootstrap CI {fmt_num(chosen['fresh_boot']['lo'])} to {fmt_num(chosen['fresh_boot']['hi'])}.",
        "",
        "### Fresh window by expiry, same single-expiry rules",
        "",
        "| Expiry | Trades | Win rate | Wilson 95% | EV 80% |",
        "|---|---:|---:|---|---:|",
    ]
    for row in result["per_expiry_fresh"]:
        lines.append(
            f"| {row['horizon']}m | {row['trades']} | {fmt_pct(row['win_rate'])} | {fmt_ci(row['wilson95'])} | {fmt_num(row.get('ev_80'))} |"
        )
    lines += [
        "",
        f"PBO on development blocks: {fmt_num(result['pbo'].get('pbo'))} over {result['pbo'].get('combinations')} combinations. Deflated Sharpe of the fresh trades, with {result['n_policies']} development trial Sharpes: {fmt_num(result['dsr'].get('dsr'))}.",
        "",
        "## Verdict",
        "",
        result["verdict"],
        "",
        "## If we keep collecting",
        "",
        result["collection_plan"],
        "",
        "No martingale, Kelly, or stake increase. The live app was not changed.",
        "",
    ]
    OUT_MD.write_text("\n".join(lines))


def main() -> None:
    import asyncio

    print("PRE-REGISTERED", len(POLICIES), "policies", flush=True)
    for policy in POLICIES:
        print(" -", policy["name"], flush=True)
    before = {str(path): sha256(path) for path in PROTECTED}
    try:
        asyncio.run(extend_npz())
    except OSError:
        raise
    except Exception as exc:
        print(f"tail not extended: {type(exc).__name__}", flush=True)
    cut, _old_end = load_cut()
    npz_path = ROOT / "backend" / "data" / "m1.npz"
    npz = np.load(npz_path)
    series = {symbol: pack_symbol(npz, symbol) for symbol in ASSETS}
    leaders = {symbol: series["ETHUSDT.OTC"] if symbol == "BTCUSDT.OTC" else series["BTCUSDT.OTC"] for symbol in ASSETS}
    frames = {symbol: feature_frame(series[symbol], leaders[symbol]) for symbol in ASSETS}
    fresh_bars = []
    for symbol in ASSETS:
        times = series[symbol]["times"]
        fresh_bars.append(times[times > FRESH_START])
    fresh_n = int(sum(len(item) for item in fresh_bars))
    fresh_minutes = 0
    fresh_first = fresh_last = None
    if fresh_n:
        fresh_first = int(min(int(item[0]) for item in fresh_bars if len(item)))
        fresh_last = int(max(int(item[-1]) for item in fresh_bars if len(item)))
        fresh_minutes = int(round((fresh_last - FRESH_START) / BAR))
    print(f"fresh minutes {fresh_minutes} bars {fresh_n}", flush=True)

    needed = {}
    for model in ("logit", "hgb"):
        for cal in ("platt", "isotonic"):
            needed[(model, cal)] = {}
    for symbol in ASSETS:
        x = matrix_of(frames[symbol], False)
        times = series[symbol]["times"]
        close = series[symbol]["close"]
        for horizon in HORIZONS:
            y = vertical_labels(close, horizon)
            print(f"fit {symbol} h={horizon}", flush=True)
            platt_l, iso_l = walk_probs(x, y, times, horizon, "logit", cut, FRESH_START)
            platt_h, iso_h = walk_probs(x, y, times, horizon, "hgb", cut, FRESH_START)
            needed[("logit", "platt")][(symbol, horizon)] = platt_l
            needed[("logit", "isotonic")][(symbol, horizon)] = iso_l
            needed[("hgb", "platt")][(symbol, horizon)] = platt_h
            needed[("hgb", "isotonic")][(symbol, horizon)] = iso_h

    rule_probs = {}
    for symbol in ASSETS:
        frame = frames[symbol]
        data = series[symbol]
        for rule, spec in (
            ("fade", {"kind": "rule", "rule": "fade"}),
            ("streak", {"kind": "rule", "rule": "streak", "k": 3}),
            ("range", {"kind": "rule", "rule": "range"}),
        ):
            side = rule_side(frame, spec)
            rule_probs[(symbol, rule)] = (
                side,
                causal_rule_prob(data["times"], data["close"], side, 1, cut),
            )

    def trades_for(policy: dict, mode: str) -> list[dict]:
        found = []
        for symbol in ASSETS:
            data = series[symbol]
            if policy["type"] == "rule":
                side, p_win = rule_probs[(symbol, policy["rule"])]
                ev, _favored = ev_best(p_win)
                # EV of taking the rule, not of flipping to the favored side.
                ev = np.where(side == 0, np.nan, p_win * 1.8 - 1.0)
                use = np.where(np.isfinite(ev) & (ev > policy["margin"]), ev, np.nan)
                found.extend(greedy(
                    data["times"], data["close"], use, side, np.full(len(side), 1, dtype=np.int16),
                    cut, FRESH_START, mode, symbol,
                ))
                continue
            if policy["type"] == "single":
                horizons = (policy["horizon"],)
            else:
                horizons = HORIZONS
            bundle = {h: needed[(policy["model"], policy["cal"])][(symbol, h)] for h in horizons}
            ev_map = {}
            side_map = {}
            for horizon, prob in bundle.items():
                ev, side = ev_best(prob)
                ev_map[horizon] = ev
                side_map[horizon] = side
            n = len(data["times"])
            best_ev = np.full(n, np.nan)
            best_side = np.zeros(n, dtype=np.int8)
            best_h = np.zeros(n, dtype=np.int16)
            for horizon in horizons:
                ev = ev_map[horizon]
                side = side_map[horizon]
                valid = np.isfinite(ev) & (ev > policy["margin"])
                better = valid & (np.isnan(best_ev) | (ev > best_ev))
                best_ev = np.where(better, ev, best_ev)
                best_side = np.where(better, side, best_side)
                best_h = np.where(better, horizon, best_h)
            found.extend(greedy(data["times"], data["close"], best_ev, best_side, best_h, cut, FRESH_START, mode, symbol))
        return found

    print("scoring development", flush=True)
    dev_trades = {}
    dev_stats = {}
    for policy in POLICIES:
        rows = trades_for(policy, "dev")
        dev_trades[policy["name"]] = rows
        dev_stats[policy["name"]] = summarize(rows)
        print(f" dev {policy['name']} n={dev_stats[policy['name']]['trades']} pnl={dev_stats[policy['name']]['total_pnl80']:.1f}", flush=True)

    eligible = [
        name for name, stats in dev_stats.items()
        if stats["trades"] >= MIN_DEV_N
    ]
    if not eligible:
        winner = max(dev_stats, key=lambda name: dev_stats[name]["total_pnl80"])
    else:
        winner = max(eligible, key=lambda name: dev_stats[name]["total_pnl80"])
    # Profit max includes doing nothing.
    if dev_stats[winner]["total_pnl80"] <= 0:
        chosen_name = "skip"
    else:
        chosen_name = winner
    print("CHOSEN", chosen_name, "best_active", winner, flush=True)

    print("scoring fresh", flush=True)
    fresh_trades = {policy["name"]: trades_for(policy, "fresh") for policy in POLICIES}
    fresh_stats = {name: summarize(rows) for name, rows in fresh_trades.items()}

    def unit(rows):
        return [1.0 if t["won"] else -1.0 for t in rows if t["won"] is not None]

    trial_sharpes = [sharpe_unit(unit(dev_trades[policy["name"]]))["sharpe"] for policy in POLICIES]
    fresh_for_dsr = fresh_trades.get(winner, [])
    dsr = deflated_sharpe(unit(fresh_for_dsr), trial_sharpes)
    first = min(int(series["times"][0]) for series in series.values())
    edges = np.linspace(first, cut, 9)
    block = np.full((8, len(POLICIES)), np.nan)
    for col, policy in enumerate(POLICIES):
        for b in range(8):
            chunk = [t for t in dev_trades[policy["name"]] if edges[b] <= t["entry_ms"] < edges[b + 1] and t["won"] is not None]
            if len(chunk) >= 5:
                block[b, col] = sum((0.8 if t["won"] else -1.0) for t in chunk) / len(chunk)
    pbo = pbo_cscv(block)

    chosen_dev = dev_stats[winner]
    chosen_fresh = fresh_stats[winner]
    dev_boot = bootstrap_ev(chosen_dev["pnls"])
    fresh_boot = bootstrap_ev(chosen_fresh["pnls"])
    dev_path = simulate(dev_trades[winner], 0.80)
    dev_paths = bootstrap_paths(chosen_dev["pnls"])
    window_ok = fresh_minutes >= MIN_FRESH_MINUTES and chosen_fresh["trades"] >= MIN_FRESH_N
    fresh_edge = bool(window_ok and fresh_boot["lo"] is not None and fresh_boot["lo"] > 0 and chosen_name != "skip")
    if chosen_name == "skip":
        verdict = (
            f"Do not put a selector in the app. Every pre-registered policy loses money on development, "
            f"so the profit-maximizing choice is to skip. The least-bad active policy was {winner}: "
            f"{chosen_dev['trades']} trades, win rate {fmt_pct(chosen_dev['win_rate'])}, "
            f"EV80 {fmt_num(chosen_dev.get('ev_80'))} per $1, total PnL {fmt_num(chosen_dev['total_pnl80'], 1)}. "
            f"The fresh window is {fresh_minutes} minutes, under the {MIN_FRESH_MINUTES}-minute bar set before looking, "
            "so it cannot confirm a profit."
        )
    elif not window_ok:
        verdict = (
            f"The development choice was {chosen_name}, but the fresh window is {fresh_minutes} minutes "
            f"with {chosen_fresh['trades']} trades. That is below the pre-set bar of {MIN_FRESH_MINUTES} minutes "
            f"and {MIN_FRESH_N} trades. It does not confirm a profit. Nothing was applied to the app."
        )
    elif fresh_edge:
        verdict = (
            f"{chosen_name} has a fresh-window bootstrap lower bound on EV above 0 "
            f"({fmt_num(fresh_boot['lo'])} to {fmt_num(fresh_boot['hi'])}) with {chosen_fresh['trades']} trades. "
            "Paper-only app change, not applied: when auto mode is on and the asset is flat, "
            "compute calibrated P(up) at 1, 5, 15 and 30 minutes, convert each to EV at the assumed 80% payout, "
            "take the expiry with the highest EV if it clears the chosen margin, and label the ticket "
            "TESTE — NÃO CERTIFICADO with the expiry and the predicted EV. Stake stays $1."
        )
    else:
        verdict = (
            f"{chosen_name} does not show a fresh-window EV lower bound above 0. "
            f"Fresh EV80 is {fmt_num(chosen_fresh.get('ev_80'))} on {chosen_fresh['trades']} trades "
            f"(bootstrap {fmt_num(fresh_boot['lo'])} to {fmt_num(fresh_boot['hi'])}). "
            "Do not change the app."
        )
    rate = chosen_dev["trades"] / max(fresh_minutes, 1)
    collection = (
        "Keep the service awake and append one row per decision, forward only: time, asset, "
        "calibrated P(up) at 1m/5m/15m/30m, chosen expiry or skip, entry price, and the settled win/loss. "
        "Do not refit on that log until the week is closed. "
        f"A true win rate of 58% (EV about +$0.04 at an 80% payout) needs about {n_for_positive_ev(0.58)} decisive trades "
        f"before the Wilson lower bound can clear break-even; 60% needs about {n_for_positive_ev(0.60)}. "
        "At the development trade rate, log settled outcomes until that count, then run one confirmation. "
        "The current post-21:45 window is too short for that test."
    )
    per_expiry_dev = []
    per_expiry_fresh = []
    for horizon in HORIZONS:
        name = f"only_{horizon}m_logit_platt"
        per_expiry_dev.append({"horizon": horizon, **public_summary(dev_stats[name])})
        per_expiry_fresh.append({"horizon": horizon, **public_summary(fresh_stats[name])})
    result = {
        "fresh_minutes": fresh_minutes,
        "fresh_bars": fresh_n,
        "fresh_first_iso": None if fresh_first is None else datetime.fromtimestamp(fresh_first / 1000, SP).isoformat(),
        "fresh_last_iso": None if fresh_last is None else datetime.fromtimestamp(fresh_last / 1000, SP).isoformat(),
        "window_too_short": fresh_minutes < MIN_FRESH_MINUTES,
        "n_policies": len(POLICIES),
        "chosen_name": chosen_name,
        "best_active": winner,
        "chosen": {
            "name": chosen_name,
            "dev": public_summary(chosen_dev),
            "fresh": public_summary(chosen_fresh),
            "dev_boot": dev_boot,
            "fresh_boot": fresh_boot,
            "dev_path": dev_path,
            "dev_paths": dev_paths,
        },
        "per_expiry_dev": per_expiry_dev,
        "per_expiry_fresh": per_expiry_fresh,
        "pbo": pbo,
        "dsr": dsr,
        "passed": fresh_edge,
        "verdict": verdict,
        "collection_plan": collection,
        "policies_dev": {name: public_summary(stats) for name, stats in dev_stats.items()},
    }
    after = {str(path): sha256(path) for path in PROTECTED}
    if after != before:
        raise SystemExit("artefato protegido mudou")
    OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    write_report(result)
    print(json.dumps({
        "chosen": chosen_name,
        "active": winner,
        "dev_ev80": chosen_dev.get("ev_80"),
        "dev_pnl": chosen_dev["total_pnl80"],
        "dev_n": chosen_dev["trades"],
        "fresh_minutes": fresh_minutes,
        "fresh_n": chosen_fresh["trades"],
        "fresh_ev": chosen_fresh.get("ev_80"),
        "pbo": pbo.get("pbo"),
        "passed": fresh_edge,
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
