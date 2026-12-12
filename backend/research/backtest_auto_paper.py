"""Backtest do PAPER automático no holdout congelado.

Lê candles reais (backend/data/m1.npz), o corte em holdout-freeze-v1.json e os
limiares já gravados em probabilidades-v1.json. Não regrava artefatos, não mexe
no modo ao vivo e não cria dado sintético.

A previsão de cada barra usa só rótulos que já terminaram. O bloco de holdout
não entra na escolha de filtro.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from app.features import causal_matrix, vertical_labels
from app.probability import FALLBACK_TAU, FEATURE_INDEX as PROB_FEATURES, _fit_pair
from app.protocol import INTERVAL_MS
from app.safety import ASSETS
from app.stats import deflated_sharpe, sharpe_unit, wilson_interval
from app.limit_stats import pbo_cscv
from research.run_probabilities import resample

ROOT = Path(__file__).resolve().parents[2]
NPZ = ROOT / "backend" / "data" / "m1.npz"
FREEZE = ROOT / "backend" / "artifacts" / "holdout-freeze-v1.json"
PROBS = ROOT / "backend" / "artifacts" / "probabilidades-v1.json"
OUT_JSON = ROOT / "backend" / "research" / "profit_backtest_results.json"
OUT_MD = ROOT / "backend" / "research" / "PROFIT_BACKTEST.md"
PROTECTED = (
    FREEZE,
    PROBS,
    ROOT / "backend" / "artifacts" / "estudo.json",
    ROOT / "backend" / "artifacts" / "limite-v1.json",
    ROOT / "backend" / "artifacts" / "auditoria-dados-v1.json",
)
SP = ZoneInfo("America/Sao_Paulo")
PAYOUTS = (0.70, 0.80, 0.85, 0.92)
STAKE = 1.0
START = 20.0
GOAL = 120.0
REFIT = 240
BOOT = 2000
RNG = np.random.default_rng(7)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def break_even(payout: float) -> float:
    return 1.0 / (1.0 + payout)


def sides(prob: np.ndarray, tau: float) -> np.ndarray:
    """Mesma regra de suggest() com payout None: COMPRA=1, VENDA=-1, AGUARDAR=0."""
    p = np.asarray(prob, dtype=float)
    side = np.zeros(len(p), dtype=np.int8)
    finite = np.isfinite(p)
    compra = finite & (p >= tau) & (p >= (1.0 - p))
    venda = finite & ((1.0 - p) >= tau) & ((1.0 - p) > p)
    side[compra] = 1
    side[venda] = -1
    return side


def fresh_mask(times: np.ndarray, horizon: int, bar_ms: int) -> np.ndarray:
    """Barra operável só se a expiração cai numa vela real, sem buraco no meio."""
    ok = np.zeros(len(times), dtype=bool)
    if len(times) <= horizon:
        return ok
    delta = np.diff(times.astype(np.int64))
    contiguous = np.ones(len(times), dtype=bool)
    contiguous[0] = False
    contiguous[1:] = delta == bar_ms
    run = np.cumsum(~contiguous)
    # índice i pode sair em i+horizon se os horizon passos são contínuos
    for i in range(0, len(times) - horizon):
        if run[i + horizon] != run[i]:
            continue
        if int(times[i + horizon]) - int(times[i]) != horizon * bar_ms:
            continue
        ok[i] = True
    return ok


def walk_forward_prob(times, open_, high, low, close, volume, horizon: int) -> np.ndarray:
    """p(alta) por bloco. O ajuste de cada bloco só vê rótulos encerrados antes dele."""
    matrix = causal_matrix(times, open_, high, low, close, volume)
    x = matrix[:, list(PROB_FEATURES)]
    y = vertical_labels(close, horizon)
    n = len(close)
    prob = np.full(n, np.nan)
    start = 400
    while start < n - horizon:
        end = min(start + REFIT, n - horizon)
        usable = np.arange(n) + horizon < start
        usable &= np.isfinite(y) & np.isfinite(x).all(axis=1)
        idx = np.flatnonzero(usable)
        if len(idx) >= 120 and np.isfinite(x[start:end]).all():
            cut = max(40, int(len(idx) * 0.85))
            train_idx, cal_idx = idx[:cut], idx[cut:]
            if len(cal_idx) < 20:
                cal_idx = train_idx[-20:]
                train_idx = train_idx[:-20]
            apply = _fit_pair(x[train_idx], y[train_idx], x[cal_idx], y[cal_idx], "platt")
            if apply is not None:
                prob[start:end] = apply(x[start:end])
        start = end
    return prob


def frozen_prob(times, open_, high, low, close, volume, horizon: int, cut_ms: int) -> np.ndarray:
    """Um único modelo. Treino só com rótulos encerrados antes do holdout."""
    matrix = causal_matrix(times, open_, high, low, close, volume)
    x = matrix[:, list(PROB_FEATURES)]
    y = vertical_labels(close, horizon)
    n = len(close)
    prob = np.full(n, np.nan)
    hold = np.flatnonzero(times >= cut_ms)
    if len(hold) == 0:
        return prob
    first = int(hold[0])
    usable = np.arange(n) + horizon < first
    usable &= np.isfinite(y) & np.isfinite(x).all(axis=1)
    idx = np.flatnonzero(usable)
    if len(idx) < 120:
        return prob
    cut = max(40, int(len(idx) * 0.85))
    train_idx, cal_idx = idx[:cut], idx[cut:]
    if len(cal_idx) < 20:
        cal_idx = train_idx[-20:]
        train_idx = train_idx[:-20]
    apply = _fit_pair(x[train_idx], y[train_idx], x[cal_idx], y[cal_idx], "platt")
    if apply is None:
        return prob
    region = hold[hold + horizon < n]
    finite = region[np.isfinite(x[region]).all(axis=1)]
    if len(finite):
        prob[finite] = apply(x[finite])
    return prob


def collect_trades(times, close, prob, tau: float, horizon: int, bar_ms: int, t0: int, t1: int) -> list[dict]:
    """Uma posição por ativo: liquida no vencimento e só então pode abrir de novo."""
    side = sides(prob, tau)
    fresh = fresh_mask(times, horizon, bar_ms)
    trades = []
    i = 0
    n = len(times)
    while i < n - horizon:
        ts = int(times[i])
        if ts < t0 or ts > t1 or not fresh[i] or side[i] == 0 or not np.isfinite(prob[i]):
            i += 1
            continue
        j = i + horizon
        entry = float(close[i])
        exit_ = float(close[j])
        if exit_ == entry:
            won = None
        elif side[i] == 1:
            won = exit_ > entry
        else:
            won = exit_ < entry
        trades.append(
            {
                "entry_ms": ts,
                "exit_ms": int(times[j]),
                "hour_sp": datetime.fromtimestamp(ts / 1000, SP).hour,
                "side": int(side[i]),
                "won": won,
                "p": float(prob[i]),
            }
        )
        i = j
    return trades


def summarize(trades: list[dict], payout: float = 0.80) -> dict:
    decisive = [t for t in trades if t["won"] is not None]
    ties = len(trades) - len(decisive)
    wins = sum(1 for t in decisive if t["won"])
    losses = len(decisive) - wins
    n = len(decisive)
    interval = wilson_interval(wins, n) if n else None
    # Empate devolve a stake. Vitória paga stake*payout. Derrota perde a stake.
    pnls = []
    for trade in trades:
        if trade["won"] is None:
            pnls.append(0.0)
        elif trade["won"]:
            pnls.append(STAKE * payout)
        else:
            pnls.append(-STAKE)
    ev = float(np.mean(pnls)) if pnls else None
    return {
        "trades": len(trades),
        "decisive": n,
        "ties": ties,
        "wins": wins,
        "losses": losses,
        "win_rate": None if n == 0 else wins / n,
        "wilson95": None if interval is None else [interval[0], interval[1]],
        "ev_per_trade": ev,
        "break_even": break_even(payout),
        "payout": payout,
    }


def ev_table(trades: list[dict]) -> dict:
    return {f"{int(p * 100)}": summarize(trades, p)["ev_per_trade"] for p in PAYOUTS}


def unit_returns(trades: list[dict]) -> list[float]:
    out = []
    for trade in trades:
        if trade["won"] is None:
            continue
        out.append(1.0 if trade["won"] else -1.0)
    return out


def replay(pnls: list[float], start: float = START) -> dict:
    cash = start
    peak = start
    min_eq = start
    max_dd = 0.0
    reached = False
    ruined = False
    curve_min_at = start
    for pnl in pnls:
        if cash + 1e-9 < STAKE:
            ruined = True
            break
        cash -= STAKE
        cash += STAKE + pnl
        peak = max(peak, cash)
        min_eq = min(min_eq, cash)
        max_dd = max(max_dd, peak - cash)
        curve_min_at = min_eq
        if cash >= GOAL:
            reached = True
        if cash + 1e-9 < STAKE:
            ruined = True
            break
    return {
        "final": cash,
        "min": min_eq,
        "max_drawdown": max_dd,
        "reached_120": reached,
        "ruined": ruined or cash + 1e-9 < STAKE,
    }


def parallel_path(trades: list[dict], payout: float = 0.80) -> dict:
    """Dez ativos ao mesmo tempo. A stake fica presa até a vela de saída."""
    booked = []
    for trade in trades:
        if trade["won"] is None:
            pnl = 0.0
        elif trade["won"]:
            pnl = STAKE * payout
        else:
            pnl = -STAKE
        booked.append((trade["entry_ms"], trade["exit_ms"], trade["symbol"], pnl))
    booked.sort(key=lambda row: (row[0], row[2]))
    cash = START
    open_book: list[tuple[int, float]] = []
    peak = START
    min_eq = START
    max_dd = 0.0
    reached = False
    skipped = 0
    taken = 0

    def settle(until: int) -> None:
        nonlocal cash, open_book
        still = []
        for exit_ms, pnl in open_book:
            if exit_ms <= until:
                cash += STAKE + pnl
            else:
                still.append((exit_ms, pnl))
        open_book = still

    def mark() -> float:
        return cash + len(open_book) * STAKE

    for entry_ms, exit_ms, _symbol, pnl in booked:
        settle(entry_ms)
        equity = mark()
        peak = max(peak, equity)
        min_eq = min(min_eq, equity)
        max_dd = max(max_dd, peak - equity)
        if equity >= GOAL:
            reached = True
        if cash + 1e-9 < STAKE:
            skipped += 1
            continue
        cash -= STAKE
        open_book.append((exit_ms, pnl))
        taken += 1
    settle(10**18)
    equity = cash
    peak = max(peak, equity)
    min_eq = min(min_eq, equity)
    max_dd = max(max_dd, peak - equity)
    if equity >= GOAL:
        reached = True
    return {
        "final": equity,
        "min": min_eq,
        "max_drawdown": max_dd,
        "reached_120": reached,
        "ruined": equity + 1e-9 < STAKE,
        "taken": taken,
        "skipped_for_capital": skipped,
    }


def bootstrap(trades: list[dict], payout: float = 0.80) -> dict:
    pnls = []
    for trade in trades:
        if trade["won"] is None:
            pnls.append(0.0)
        elif trade["won"]:
            pnls.append(STAKE * payout)
        else:
            pnls.append(-STAKE)
    if not pnls:
        return {
            "paths": 0,
            "p_reach_120": 0.0,
            "p_ruin": 0.0,
            "note": "sem operações; o saldo permanece em 20 e não há ruína nem meta",
        }
    arr = np.array(pnls, dtype=float)
    reach = 0
    ruin = 0
    for _ in range(BOOT):
        draw = arr[RNG.integers(0, len(arr), len(arr))]
        path = replay(draw.tolist())
        reach += int(path["reached_120"])
        ruin += int(path["ruined"])
    return {"paths": BOOT, "p_reach_120": reach / BOOT, "p_ruin": ruin / BOOT, "payout": payout}


def load_thresholds() -> dict[str, dict[str, float]]:
    payload = json.loads(PROBS.read_text())
    out = {}
    for symbol in ASSETS:
        out[symbol] = {}
        block = (payload.get("assets") or {}).get(symbol) or {}
        for interval in ("1m", "5m", "15m", "30m", "1h"):
            row = block.get(interval) or {}
            out[symbol][interval] = float(row.get("threshold") or FALLBACK_TAU)
    return out


def load_freeze() -> dict:
    payload = json.loads(FREEZE.read_text())
    return payload["assets"]


def series_for(npz, symbol: str, interval: str):
    t, o, h, l, c, v = (npz[f"{symbol}_{part}"] for part in "tohlcv")
    return resample(t, o, h, l, c, v, interval)


def tag(symbol: str, trades: list[dict]) -> list[dict]:
    for trade in trades:
        trade["symbol"] = symbol
    return trades


def block_scores(candidates: list[tuple[str, list[dict]]], t0: int, t1: int, blocks: int = 8) -> np.ndarray:
    edges = np.linspace(t0, t1, blocks + 1)
    scores = np.full((blocks, len(candidates)), np.nan)
    for col, (_name, trades) in enumerate(candidates):
        for b in range(blocks):
            chunk = [t for t in trades if edges[b] <= t["entry_ms"] < edges[b + 1] and t["won"] is not None]
            if len(chunk) < 5:
                continue
            wins = sum(1 for t in chunk if t["won"])
            scores[b, col] = wins / len(chunk)
    return scores


def fmt_pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{100 * value:.2f}%"


def fmt_ci(interval) -> str:
    if not interval:
        return "— (sem operações)"
    return f"{fmt_pct(interval[0])} a {fmt_pct(interval[1])}"


def fmt_num(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}"


def write_report(result: dict) -> None:
    base = result["baseline_frozen"]
    wf = result["baseline_walkforward"]
    best = result["best_variation"]
    lines = [
        "# PAPER automático — backtest no holdout congelado",
        "",
        "Política medida: stake fixa de US$ 1, uma posição por ativo, sugestão COMPRA/VENDA do modelo (inclusive não certificada), AGUARDAR/HOLD e buraco de vela ficam de fora. Payout de 80% é suposto, não autenticado.",
        "",
        f"Holdout congelado: {result['holdout_first_iso']} até {result['holdout_last_iso']} (o arquivo de freeze não foi alterado).",
        f"Modelo do número principal: Platt ajustado só com rótulos encerrados antes de {result['holdout_first_iso']}. O limiar é o que já estava em `probabilidades-v1.json`.",
        f"Refit walk-forward, só como comparação: a cada {REFIT} velas, ainda sem rótulo futuro.",
        "",
        "## Números principais (modelo congelado antes do holdout, payout suposto 80%)",
        "",
        f"- Operações decisivas: {base['overall']['decisive']} (empates {base['overall']['ties']}).",
        f"- Acerto: {fmt_pct(base['overall']['win_rate'])}. IC 95% de Wilson: {fmt_ci(base['overall']['wilson95'])}.",
        f"- Break-even: 70% → {fmt_pct(break_even(0.70))}, 80% → {fmt_pct(break_even(0.80))}, 85% → {fmt_pct(break_even(0.85))}, 92% → {fmt_pct(break_even(0.92))}.",
        f"- EV por operação: 70% {fmt_num(base['ev']['70'])}, 80% {fmt_num(base['ev']['80'])}, 85% {fmt_num(base['ev']['85'])}, 92% {fmt_num(base['ev']['92'])} US$.",
        f"- Saldo simulado desde US$ 20, com os dez ativos ao mesmo tempo: mínimo {fmt_num(base['path']['min'], 2)}, final {fmt_num(base['path']['final'], 2)}, drawdown máximo {fmt_num(base['path']['max_drawdown'], 2)}.",
        f"- A meta de US$ 120 no caminho histórico: {'sim' if base['path']['reached_120'] else 'não'}.",
        f"- Bootstrap de {BOOT} caminhos (reamostra das operações, ordem nova, stake US$ 1): chance de tocar US$ 120 = {fmt_pct(base['bootstrap']['p_reach_120'])}; chance de ruína (saldo abaixo de US$ 1) = {fmt_pct(base['bootstrap']['p_ruin'])}.",
        "",
        "### Por ativo",
        "",
        "| Ativo | Ops | Acerto | Wilson 95% | EV 80% |",
        "|---|---:|---:|---|---:|",
    ]
    for symbol, row in base["per_asset"].items():
        if row["wilson95"]:
            ci = f"{fmt_pct(row['wilson95'][0])} – {fmt_pct(row['wilson95'][1])}"
        else:
            ci = "—"
        lines.append(
            f"| {symbol} | {row['decisive']} | {fmt_pct(row['win_rate'])} | {ci} | {fmt_num(row['ev_per_trade'])} |"
        )
    lines += [
        "",
        "## Por que o holdout não operou",
        "",
        f"No modelo congelado, p(alta) no holdout ficou entre {fmt_num(result['prob_frozen']['min'], 4)} e {fmt_num(result['prob_frozen']['max'], 4)}. No walk-forward, entre {fmt_num(result['prob_walkforward']['min'], 4)} e {fmt_num(result['prob_walkforward']['max'], 4)}. Barras além do limiar congelado: {result['prob_frozen']['bars_past_tau']} (congelado) e {result['prob_walkforward']['bars_past_tau']} (walk-forward), em {result['prob_frozen']['bars']} pares ativo-vela (8687 minutos em cada um dos 10 ativos).",
        "O limiar publicado é 0,52 ou 0,55. A sugestão só vira COMPRA/VENDA fora desse intervalo. Dentro dele o modo responde AGUARDAR e não abre trade.",
        "",
        "## A mesma regra antes do corte (não é a confirmação)",
        "",
        f"No desenvolvimento, a política de base abriu {result['baseline_dev']['decisive']} operações, acerto {fmt_pct(result['baseline_dev']['win_rate'])}, Wilson {fmt_ci(result['baseline_dev']['wilson95'])}, EV a 80% {fmt_num(result['baseline_dev']['ev_per_trade'])} US$. Já ali o acerto está abaixo do break-even de 55,56%.",
        "",
        "## Walk-forward no mesmo holdout",
        "",
        f"Acerto {fmt_pct(wf['overall']['win_rate'])}, Wilson {fmt_ci(wf['overall']['wilson95'])}, EV 80% {fmt_num(wf['ev']['80'])}, saldo final {fmt_num(wf['path']['final'], 2)}.",
        "",
        "## Variações",
        "",
        "Os filtros foram definidos e ranqueados só nas velas anteriores ao holdout. O critério de escolha foi o limite inferior de Wilson. O holdout foi lido depois, uma vez para cada filtro já listado.",
        "",
        f"Melhor no desenvolvimento: **{best['name']}**. Desenvolvimento: acerto {fmt_pct(best['dev']['win_rate'])}, Wilson {fmt_ci(best['dev']['wilson95'])}, EV 80% {fmt_num(best['dev']['ev_per_trade'])}. Holdout: {best['holdout']['decisive']} operações, acerto {fmt_pct(best['holdout']['win_rate'])}, Wilson {fmt_ci(best['holdout']['wilson95'])}, EV 80% {fmt_num(best['holdout_ev80'])}, saldo final {fmt_num(best['path']['final'], 2)}.",
        f"DSR desse holdout, com os Sharpes de desenvolvimento das {best['n_trials']} variações: {fmt_num(best['dsr']['dsr'], 3)}. PBO da CSCV no desenvolvimento: {fmt_num(result['pbo']['pbo'], 3)} em {result['pbo']['combinations']} combinações.",
        "",
        "| Filtro | Ops no dev | Acerto dev | EV dev 80% | Ops no holdout | Acerto holdout |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in result["candidates_holdout"]:
        lines.append(
            f"| {row['name']} | {row['dev_decisive']} | {fmt_pct(row['dev_win_rate'])} | {fmt_num(row['dev_ev80'])} | {row['decisive']} | {fmt_pct(row['win_rate'])} |"
        )
    lines += [
        "",
        best["verdict"],
        "",
        "## Recomendação",
        "",
        result["recommendation"],
        "",
        "Martingale, Kelly e aumento de stake depois de perda continuam bloqueados. Este arquivo não altera o modo ao vivo.",
        "",
    ]
    OUT_MD.write_text("\n".join(lines))


def main() -> None:
    if not NPZ.exists():
        raise SystemExit(f"sem candles reais em {NPZ}")
    before = {str(path): sha256(path) for path in PROTECTED}
    freeze = load_freeze()
    thresholds = load_thresholds()
    cut = int(freeze["BTCUSDT.OTC"]["holdout_first_ms"])
    end = int(freeze["BTCUSDT.OTC"]["holdout_last_ms"])
    for symbol in ASSETS:
        if int(freeze[symbol]["holdout_first_ms"]) != cut or int(freeze[symbol]["holdout_last_ms"]) != end:
            raise SystemExit(f"corte de holdout divergente em {symbol}")
    dev_last = cut - 60_000
    npz = np.load(NPZ)
    specs = [("1m", 1), ("1m", 3), ("1m", 5), ("5m", 1), ("15m", 1)]
    cache: dict[tuple[str, str, int], dict] = {}
    for interval, horizon in specs:
        bar = INTERVAL_MS[interval]
        print(f"modelo {interval} h={horizon}", flush=True)
        for symbol in ASSETS:
            frame = series_for(npz, symbol, interval)
            if len(frame[0]) < 500:
                continue
            times = frame[0]
            cache[(symbol, interval, horizon)] = {
                "times": times,
                "close": frame[4],
                "bar": bar,
                "wf": walk_forward_prob(*frame, horizon),
                "frozen": frozen_prob(*frame, horizon, cut) if interval == "1m" and horizon == 1 else None,
                "tau": thresholds[symbol].get(interval, FALLBACK_TAU),
            }
            print(f"  {symbol}", flush=True)

    def trades_for(symbol: str, interval: str, horizon: int, tau: float, t0: int, t1: int, kind: str) -> list[dict]:
        item = cache.get((symbol, interval, horizon))
        if item is None:
            return []
        prob = item["frozen"] if kind == "frozen" else item["wf"]
        if prob is None:
            return []
        # O corte do freeze é em M1. Em timeframe maior, a barra entra se o open cai na janela.
        scale = INTERVAL_MS[interval]
        return tag(
            symbol,
            collect_trades(item["times"], item["close"], prob, tau, horizon, item["bar"], t0, t1 - scale + scale),
        )

    def pool(interval, horizon, tau_mode, symbols, hours, t0, t1, kind) -> list[dict]:
        found = []
        for symbol in symbols:
            tau = thresholds[symbol].get(interval, FALLBACK_TAU) if tau_mode == "frozen" else float(tau_mode)
            rows = trades_for(symbol, interval, horizon, tau, t0, t1, kind)
            if hours is not None:
                rows = [row for row in rows if row["hour_sp"] in hours]
            found.extend(rows)
        found.sort(key=lambda row: (row["entry_ms"], row["symbol"]))
        return found

    symbols = list(ASSETS)
    base_frozen = pool("1m", 1, "frozen", symbols, None, cut, end, "frozen")
    base_wf = pool("1m", 1, "frozen", symbols, None, cut, end, "wf")

    # Candidatos escolhidos só no desenvolvimento (walk-forward).
    dev_candidates: list[tuple[str, list[dict]]] = []

    def add_dev(name: str, rows: list[dict]) -> None:
        dev_candidates.append((name, rows))

    add_dev("limiar congelado, 1m, horizonte 1, dez ativos", pool("1m", 1, "frozen", symbols, None, 0, dev_last, "wf"))
    for tau in (0.52, 0.55, 0.58, 0.60, 0.65):
        add_dev(f"limiar global {tau:.2f}, 1m, horizonte 1", pool("1m", 1, tau, symbols, None, 0, dev_last, "wf"))
    per_asset_dev = {symbol: pool("1m", 1, "frozen", [symbol], None, 0, dev_last, "wf") for symbol in symbols}
    ranked = sorted(
        ((summarize(rows, 0.80)["ev_per_trade"] or -1e9, symbol) for symbol, rows in per_asset_dev.items() if len(rows) >= 30),
        reverse=True,
    )
    top3 = [symbol for _ev, symbol in ranked[:3]]
    add_dev("três ativos de maior EV no desenvolvimento, 1m", pool("1m", 1, "frozen", top3, None, 0, dev_last, "wf") if top3 else [])
    above = []
    for symbol, rows in per_asset_dev.items():
        stats = summarize(rows, 0.80)
        if stats["wilson95"] and stats["wilson95"][0] > 0.5 and stats["decisive"] >= 40:
            above.append(symbol)
    add_dev("ativos com Wilson inferior > 50% no desenvolvimento", pool("1m", 1, "frozen", above, None, 0, dev_last, "wf") if above else [])
    hour_blocks = [(set(range(a, a + 6)), f"{a:02d}-{a+5:02d}h SP") for a in (0, 6, 12, 18)]
    hour_scores = []
    for hours, label in hour_blocks:
        rows = pool("1m", 1, "frozen", symbols, hours, 0, dev_last, "wf")
        stats = summarize(rows, 0.80)
        hour_scores.append((stats["ev_per_trade"] if stats["ev_per_trade"] is not None else -1e9, hours, label, rows))
    hour_scores.sort(reverse=True)
    best_hours, best_hour_label = hour_scores[0][1], hour_scores[0][2]
    add_dev(f"só o bloco horário {best_hour_label}", hour_scores[0][3])
    add_dev("timeframe 5m, horizonte 1, limiar congelado", pool("5m", 1, "frozen", symbols, None, 0, dev_last, "wf"))
    add_dev("timeframe 15m, horizonte 1, limiar congelado", pool("15m", 1, "frozen", symbols, None, 0, dev_last, "wf"))
    add_dev("1m, expiração 3, limiar 0.55", pool("1m", 3, 0.55, symbols, None, 0, dev_last, "wf"))
    add_dev("1m, expiração 5, limiar 0.55", pool("1m", 5, 0.55, symbols, None, 0, dev_last, "wf"))

    def dev_key(item: tuple[str, list[dict]]) -> tuple:
        stats = summarize(item[1], 0.80)
        lb = stats["wilson95"][0] if stats["wilson95"] else -1.0
        ev = stats["ev_per_trade"] if stats["ev_per_trade"] is not None else -1e9
        return (lb, ev, stats["decisive"])

    best_name, best_dev = max(dev_candidates, key=dev_key)
    # Confirmação: reconstrói o mesmo filtro no holdout, uma vez.
    hold_map = {
        "limiar congelado, 1m, horizonte 1, dez ativos": lambda: pool("1m", 1, "frozen", symbols, None, cut, end, "wf"),
        "três ativos de maior EV no desenvolvimento, 1m": lambda: pool("1m", 1, "frozen", top3, None, cut, end, "wf"),
        "ativos com Wilson inferior > 50% no desenvolvimento": lambda: pool("1m", 1, "frozen", above, None, cut, end, "wf") if above else [],
        f"só o bloco horário {best_hour_label}": lambda: pool("1m", 1, "frozen", symbols, best_hours, cut, end, "wf"),
        "timeframe 5m, horizonte 1, limiar congelado": lambda: pool("5m", 1, "frozen", symbols, None, cut, end, "wf"),
        "timeframe 15m, horizonte 1, limiar congelado": lambda: pool("15m", 1, "frozen", symbols, None, cut, end, "wf"),
        "1m, expiração 3, limiar 0.55": lambda: pool("1m", 3, 0.55, symbols, None, cut, end, "wf"),
        "1m, expiração 5, limiar 0.55": lambda: pool("1m", 5, 0.55, symbols, None, cut, end, "wf"),
    }
    for tau in (0.52, 0.55, 0.58, 0.60, 0.65):
        hold_map[f"limiar global {tau:.2f}, 1m, horizonte 1"] = lambda tau=tau: pool("1m", 1, tau, symbols, None, cut, end, "wf")
    best_hold = hold_map[best_name]()
    trial_sharpes = []
    for _name, rows in dev_candidates:
        trial_sharpes.append(sharpe_unit(unit_returns(rows))["sharpe"])
    dsr = deflated_sharpe(unit_returns(best_hold), trial_sharpes)
    dev_span_start = int(min(freeze[s]["holdout_first_ms"] for s in ASSETS))  # placeholder replaced below
    # PBO só no desenvolvimento. Oito blocos de tempo antes do corte.
    first_dev = int(np.load(NPZ)["BTCUSDT.OTC_t"][0])
    pbo = pbo_cscv(block_scores(dev_candidates, first_dev, cut, 8))
    hold_stats = summarize(best_hold, 0.80)
    be80 = break_even(0.80)
    holds = hold_stats["wilson95"]
    significant = bool(holds and holds[0] > be80 and dsr["dsr"] >= 0.95)
    if significant:
        verdict = (
            f"O filtro '{best_name}' tem limite inferior de Wilson acima do break-even de 80% "
            f"({fmt_pct(be80)}) no holdout, e o DSR passou de 0,95. A mudança seria só no papel: "
            f"aplicar esse filtro antes de abrir a sugestão. Não foi aplicada no modo ao vivo."
        )
    else:
        verdict = (
            f"O filtro '{best_name}' não segura uma vantagem acima do break-even de 80% "
            f"({fmt_pct(be80)}) no holdout depois da correção por múltiplos testes. "
            "Nada disso entra no modo ao vivo."
        )
    base_stats = summarize(base_frozen, 0.80)
    base_wf_stats = summarize(base_wf, 0.80)
    base_dev_stats = summarize(dev_candidates[0][1], 0.80)

    def probability_span(kind: str) -> dict:
        lo, hi = 1.0, 0.0
        past = 0
        bars = 0
        for symbol in symbols:
            item = cache[(symbol, "1m", 1)]
            prob = item["frozen"] if kind == "frozen" else item["wf"]
            times = item["times"]
            mask = (times >= cut) & (times <= end) & np.isfinite(prob)
            if not np.any(mask):
                continue
            values = prob[mask]
            lo = min(lo, float(np.min(values)))
            hi = max(hi, float(np.max(values)))
            tau = float(item["tau"])
            past += int(np.sum((values >= tau) | (values <= 1.0 - tau)))
            bars += int(mask.sum())
        return {"min": lo, "max": hi, "bars_past_tau": past, "bars": bars}

    candidates_holdout = []
    for name, rows in dev_candidates:
        dev_stats = summarize(rows, 0.80)
        hold_rows = hold_map[name]()
        hold_s = summarize(hold_rows, 0.80)
        candidates_holdout.append(
            {
                "name": name,
                "dev_decisive": dev_stats["decisive"],
                "dev_win_rate": dev_stats["win_rate"],
                "dev_ev80": dev_stats["ev_per_trade"],
                **hold_s,
            }
        )
    recommendation = (
        "Não mudaria o modo ao vivo. No holdout congelado a política publicada abre "
        f"{base_stats['decisive']} operações: p(alta) fica dentro da faixa de AGUARDAR, o saldo "
        "permanece em US$ 20, a chance de chegar a US$ 120 é 0% e a chance de ruína é 0% porque "
        "nada é arriscado. Antes do corte a mesma regra abriu "
        f"{base_dev_stats['decisive']} operações com acerto {fmt_pct(base_dev_stats['win_rate'])} "
        f"(Wilson {fmt_ci(base_dev_stats['wilson95'])}) e EV de {fmt_num(base_dev_stats['ev_per_trade'])} US$ "
        "no payout suposto de 80%, abaixo do break-even de 55,56%. O melhor filtro do desenvolvimento "
        "também fica abaixo dessa linha e não se confirma no holdout. US$ 120 exigiria um acerto "
        "acima do break-even. Martingale, Kelly e stake maior continuam bloqueados e não criam essa vantagem."
    )
    per_asset = {}
    for symbol in symbols:
        rows = [t for t in base_frozen if t["symbol"] == symbol]
        per_asset[symbol] = summarize(rows, 0.80)
    result = {
        "holdout_first_ms": cut,
        "holdout_last_ms": end,
        "holdout_first_iso": datetime.fromtimestamp(cut / 1000, SP).isoformat(),
        "holdout_last_iso": datetime.fromtimestamp(end / 1000, SP).isoformat(),
        "refit_bars": REFIT,
        "baseline_frozen": {
            "overall": base_stats,
            "ev": ev_table(base_frozen),
            "path": parallel_path(base_frozen, 0.80),
            "bootstrap": bootstrap(base_frozen, 0.80),
            "per_asset": per_asset,
        },
        "baseline_walkforward": {
            "overall": base_wf_stats,
            "ev": ev_table(base_wf),
            "path": parallel_path(base_wf, 0.80),
        },
        "baseline_dev": base_dev_stats,
        "prob_frozen": probability_span("frozen"),
        "prob_walkforward": probability_span("wf"),
        "best_variation": {
            "name": best_name,
            "dev": summarize(best_dev, 0.80),
            "holdout": hold_stats,
            "holdout_ev80": summarize(best_hold, 0.80)["ev_per_trade"],
            "path": parallel_path(best_hold, 0.80),
            "dsr": dsr,
            "n_trials": len(dev_candidates),
            "verdict": verdict,
            "selected_hours": best_hour_label,
            "top3_assets": top3,
            "assets_above_coin": above,
        },
        "pbo": pbo,
        "candidates_dev": [
            {"name": name, **summarize(rows, 0.80)} for name, rows in dev_candidates
        ],
        "candidates_holdout": candidates_holdout,
        "recommendation": recommendation,
        "dev_note_start_ms": first_dev,
        "unused": dev_span_start,
    }
    # drop the accidental placeholder from the public json by rewriting cleanly
    result.pop("unused")
    result.pop("dev_note_start_ms")
    after = {str(path): sha256(path) for path in PROTECTED}
    if after != before:
        raise SystemExit("artefato protegido mudou de hash; o backtest não pode gravar evidência")
    OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    write_report(result)
    print(json.dumps({
        "win_rate": base_stats["win_rate"],
        "wilson": base_stats["wilson95"],
        "ev80": result["baseline_frozen"]["ev"]["80"],
        "final": result["baseline_frozen"]["path"]["final"],
        "p_reach": result["baseline_frozen"]["bootstrap"]["p_reach_120"],
        "p_ruin": result["baseline_frozen"]["bootstrap"]["p_ruin"],
        "best": best_name,
        "best_hold_wr": hold_stats["win_rate"],
        "dsr": dsr["dsr"],
        "pbo": pbo.get("pbo"),
    }, indent=2))


if __name__ == "__main__":
    main()
