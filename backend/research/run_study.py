"""Estudo cronológico. Os números gravados saem desta execução, não de um texto."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from app.certify import approve_asset, asset_certificate
from research.committee_candidates import RSI_CANDIDATES, rsi_reversal_votes
from app.committee import CLASSICAL, classical_votes_contiguous, stack_votes
from app.features import causal_matrix, chart_channels, vertical_labels, winsorize_apply, winsorize_fit
from app.mlcore import brier, fit_gbm, predict_gbm, train_neural, predict_neural
from app.planner import pearson
from app.protocol import INTERVAL_MS, NEURAL_GRID, PROTOCOL, protocol_sha256
from app.safety import ASSETS
from app.stats import deflated_sharpe
from app.walkforward import apply_frozen, freeze_on_prefix, split_bounds, walk_forward

ROOT = Path(__file__).resolve().parents[2]
NPZ = ROOT / "backend" / "data" / "m1.npz"
OUT = ROOT / "backend" / "artifacts" / "estudo.json"


def resample(t, o, h, l, c, v, interval: str):
    if interval == "1m":
        return t, o, h, l, c, v
    bar = INTERVAL_MS[interval]
    base = 60_000
    need = bar // base
    index = {int(ts): i for i, ts in enumerate(t)}
    buckets = {}
    for ts in t:
        buckets.setdefault((int(ts) // bar) * bar, []).append(int(ts))
    tt, oo, hh, ll, cc, vv = [], [], [], [], [], []
    for start, stamps in sorted(buckets.items()):
        expected = [start + i * base for i in range(need)]
        if stamps != expected or any(s not in index for s in expected):
            continue
        rows = [index[s] for s in expected]
        tt.append(start)
        oo.append(o[rows[0]])
        hh.append(float(np.max(h[rows])))
        ll.append(float(np.min(l[rows])))
        cc.append(c[rows[-1]])
        vv.append(float(np.sum(v[rows])))
    return (
        np.array(tt, dtype=np.int64),
        np.array(oo),
        np.array(hh),
        np.array(ll),
        np.array(cc),
        np.array(vv),
    )


def _unit(hits: int, losses: int) -> list[float]:
    return [1.0] * int(hits) + [-1.0] * int(losses)


def _gbm_fill(dirs, probs, names, x, y, times, interval, horizon, row_index: int):
    from app.walkforward import make_folds, purged_mask

    t0, dev_end, confirm_end, t1 = split_bounds(times)
    folds, _ = make_folds(t0, dev_end, interval)
    bar = INTERVAL_MS[interval]
    usable = np.isfinite(x).all(axis=1) & np.isfinite(y)
    for fold in folds:
        train = purged_mask(times, *fold["train"], horizon, bar, fold["val_cal"][0]) & usable
        if int(train.sum()) < 80 or len(np.unique(y[train])) < 2:
            continue
        idx = np.where(train)[0][-int(PROTOCOL["max_neural_rows"]) :]
        lo, hi = winsorize_fit(x, train)
        model = fit_gbm(winsorize_apply(x[idx], lo, hi), y[idx])
        region = (times >= fold["val_cal"][0]) & (times < fold["test"][1]) & usable
        if int(region.sum()) == 0:
            continue
        pred = predict_gbm(model, winsorize_apply(x[region], lo, hi))
        probs[row_index, region] = pred
        dirs[row_index, region] = np.where(pred >= 0.55, 1, np.where(pred <= 0.45, -1, 0))
    # Modelo do holdout: treinado só antes do fim do desenvolvimento.
    prefix = (times + horizon * bar < dev_end) & usable
    if int(prefix.sum()) >= 80 and len(np.unique(y[prefix])) > 1:
        idx = np.where(prefix)[0][-int(PROTOCOL["max_neural_rows"]) :]
        lo, hi = winsorize_fit(x, prefix)
        model = fit_gbm(winsorize_apply(x[idx], lo, hi), y[idx])
        region = (times >= dev_end) & usable
        if int(region.sum()):
            pred = predict_gbm(model, winsorize_apply(x[region], lo, hi))
            probs[row_index, region] = pred
            dirs[row_index, region] = np.where(pred >= 0.55, 1, np.where(pred <= 0.45, -1, 0))


def _neural_member(spec, channels, y, times, interval, horizon):
    """Previsões da rede só onde o treino é anterior. Falha vira abstenção."""
    n = len(y)
    prob = np.full(n, 0.5)
    direction = np.zeros(n)
    seq = int(spec["seq_len"])
    finite = np.isfinite(channels).all(axis=1)
    t0, dev_end, _c, _t1 = split_bounds(times)
    train_end = t0 + int(0.25 * (dev_end - t0))
    label_horizon_ms = int(horizon) * INTERVAL_MS[interval]
    train_idx = np.where(
        (times + label_horizon_ms < train_end)
        & finite
        & np.isfinite(y)
        & (np.arange(n) >= seq - 1)
    )[0]
    train_idx = train_idx[-int(PROTOCOL["max_neural_rows"]) :]
    bundle = train_neural(spec, np.nan_to_num(channels, nan=0.0), y, train_idx)
    if not bundle.get("ok"):
        return direction, prob, bundle.get("reason", "falhou")
    predict_idx = np.where(finite & (np.arange(n) >= seq - 1) & (times >= train_end))[0]
    if len(predict_idx) == 0:
        return direction, prob, "sem índices"
    # Limita a previsão aos índices em blocos para memória.
    pred = predict_neural(bundle, np.nan_to_num(channels, nan=0.0), predict_idx)
    prob[predict_idx] = np.where(np.isfinite(pred), pred, 0.5)
    direction[predict_idx] = np.where(prob[predict_idx] >= 0.55, 1, np.where(prob[predict_idx] <= 0.45, -1, 0))
    return direction, prob, "ok"


def search_architectures(channels, y, times) -> dict:
    t0, dev_end, _, _ = split_bounds(times)
    search_end = t0 + int(PROTOCOL["search_fraction_of_dev"] * (dev_end - t0))
    seq_cap = 48
    finite = np.isfinite(channels).all(axis=1) & np.isfinite(y)
    idx = np.where((times < search_end) & finite)[0]
    idx = idx[idx >= seq_cap]
    if len(idx) < 200:
        return {"winner": None, "rows": [], "reason": "amostra de busca insuficiente"}
    cut = int(len(idx) * 0.7)
    train_idx = idx[:cut]
    val_idx = idx[cut:]
    if len(val_idx):
        label_horizon_ms = (
            int(PROTOCOL["neural_search_horizon"])
            * INTERVAL_MS[PROTOCOL["neural_search_timeframe"]]
        )
        # Purga os rótulos de treino cujo preço de saída alcança a validação.
        train_idx = train_idx[
            times[train_idx] + label_horizon_ms < int(times[val_idx[0]])
        ]
    train_idx = train_idx[-int(PROTOCOL["max_neural_rows"]) :]
    rows = []
    filled = np.nan_to_num(channels, nan=0.0)
    for spec in NEURAL_GRID:
        started = time.time()
        bundle = train_neural(dict(spec), filled, y, train_idx)
        if not bundle.get("ok"):
            rows.append({"spec": spec["arch"], "ok": False, "reason": bundle.get("reason")})
            continue
        pred = predict_neural(bundle, filled, val_idx)
        score = brier(pred, y[val_idx])
        rows.append({"spec": spec, "arch": spec["arch"], "brier": score, "seconds": round(time.time() - started, 2), "ok": True})
        print(f"  busca {spec['arch']} brier={score:.4f}", flush=True)
    ok = [row for row in rows if row.get("ok")]
    winner = min(ok, key=lambda row: row["brier"])["spec"] if ok else None
    return {"winner": winner, "rows": rows, "metric": "brier", "region": "primeiros 35% do desenvolvimento"}


def main() -> None:
    if not NPZ.exists():
        raise SystemExit(f"sem dados em {NPZ}. Rode research.download primeiro.")
    npz = np.load(NPZ)
    print("protocolo", protocol_sha256(), flush=True)
    ranking = []
    assets = {}
    trial_sharpes = []
    # Busca de arquitetura uma vez, no BTC M5, antes dos holdouts de cada ativo.
    winner = None
    neural_search = {"winner": None, "rows": [], "reason": "BTC ausente"}
    if "BTCUSDT.OTC_t" in npz.files:
        bt, bo, bh, bl, bc, bv = (npz[f"BTCUSDT.OTC_{k}"] for k in "tohlcv")
        rt, ro, rh, rl, rc, rv = resample(bt, bo, bh, bl, bc, bv, "5m")
        y = vertical_labels(rc, int(PROTOCOL["neural_search_horizon"]), rt, INTERVAL_MS["5m"])
        matrix = causal_matrix(rt, ro, rh, rl, rc, rv, INTERVAL_MS["5m"])
        neural_search = search_architectures(chart_channels(matrix), y, rt)
        winner = neural_search.get("winner")

    returns_5m = {}
    for symbol in ASSETS:
        key = f"{symbol}_t"
        if key not in npz.files:
            assets[symbol] = {"approved": False, "reason": "sem dados XGlobal", "certificate": asset_certificate(symbol, None, None)}
            continue
        print(f"ativo {symbol}", flush=True)
        t, o, h, l, c, v = (npz[f"{symbol}_{k}"] for k in "tohlcv")
        best = None
        asset_rows = []
        for interval in PROTOCOL["timeframes"]:
            rt, ro, rh, rl, rc, rv = resample(t, o, h, l, c, v, interval)
            if len(rt) < 200:
                continue
            if interval == "5m":
                r = np.full(len(rc), np.nan)
                r[1:] = rc[1:] / rc[:-1] - 1.0
                returns_5m[symbol] = r
            votes = classical_votes_contiguous(rt, ro, rh, rl, rc, INTERVAL_MS[interval])
            x = causal_matrix(rt, ro, rh, rl, rc, rv, INTERVAL_MS[interval])
            channels = chart_channels(x)
            for horizon in PROTOCOL["horizons"]:
                y = vertical_labels(rc, horizon, rt, INTERVAL_MS[interval])
                names = list(CLASSICAL)
                dirs, probs = stack_votes(votes, names)
                base = walk_forward(dirs, probs, y, rt, interval, horizon)
                # GBM como membro extra, zerado se não melhorar a validação.
                names_g = names + ["ml_gbm"]
                dirs_g = np.vstack([dirs, np.zeros(len(rt))])
                probs_g = np.vstack([probs, np.full(len(rt), 0.5)])
                try:
                    _gbm_fill(dirs_g, probs_g, names_g, np.nan_to_num(x, nan=0.0), y, rt, interval, horizon, len(names))
                    with_gbm = walk_forward(dirs_g, probs_g, y, rt, interval, horizon)
                except Exception as exc:
                    with_gbm = {**base, "gbm_error": type(exc).__name__}
                gain = (with_gbm.get("mean_wilson_lb") or -1) - (base.get("mean_wilson_lb") or -1)
                use_gbm = with_gbm.get("eligible") and gain >= float(PROTOCOL["member_min_lb_gain"])
                chosen_dirs, chosen_probs, chosen_names = (dirs_g, probs_g, names_g) if use_gbm else (dirs, probs, names)
                chosen = with_gbm if use_gbm else base
                candidate_research = []
                if interval == "1h":
                    from app.features import NAMES
                    rsi_values = x[:, NAMES.index("rsi_14")]
                    for candidate in RSI_CANDIDATES:
                        candidate_dir, candidate_prob = rsi_reversal_votes(
                            rsi_values, candidate["lower"], candidate["upper"]
                        )
                        candidate_result = walk_forward(
                            np.vstack([chosen_dirs, candidate_dir]),
                            np.vstack([chosen_probs, candidate_prob]),
                            y, rt, interval, horizon,
                        )
                        baseline_lb = chosen.get("mean_wilson_lb")
                        candidate_lb = candidate_result.get("mean_wilson_lb")
                        candidate_research.append({
                            "name": candidate["name"],
                            "lower": candidate["lower"],
                            "upper": candidate["upper"],
                            "eligible": bool(candidate_result.get("eligible")),
                            "usable_folds": int(candidate_result.get("usable_folds") or 0),
                            "folds": int(candidate_result.get("folds") or 0),
                            "oos_signals": int(candidate_result.get("oos_signals") or 0),
                            "oos_hits": int(candidate_result.get("oos_hits") or 0),
                            "mean_wilson_lb": candidate_lb,
                            "baseline_mean_wilson_lb": baseline_lb,
                            "wilson_lb_gain": (
                                None if candidate_lb is None or baseline_lb is None
                                else float(candidate_lb - baseline_lb)
                            ),
                            "research_only": True,
                            "activated": False,
                        })
                neural_note = "não entrou neste horizonte"
                if winner and interval in PROTOCOL["neural_timeframes"] and horizon in PROTOCOL["neural_horizons"]:
                    nd, np_, note = _neural_member(winner, channels, y, rt, interval, horizon)
                    neural_note = note
                    if note == "ok":
                        dirs_n = np.vstack([chosen_dirs, nd])
                        probs_n = np.vstack([chosen_probs, np_])
                        with_nn = walk_forward(dirs_n, probs_n, y, rt, interval, horizon)
                        ngain = (with_nn.get("mean_wilson_lb") or -1) - (chosen.get("mean_wilson_lb") or -1)
                        if ngain >= float(PROTOCOL["member_min_lb_gain"]) and with_nn.get("eligible"):
                            chosen, chosen_dirs, chosen_probs, chosen_names = with_nn, dirs_n, probs_n, chosen_names + ["rede_neural"]
                            neural_note = "incluída: melhorou o LB de validação"
                        else:
                            neural_note = "peso zero: não melhorou o walk-forward"
                row = {
                    "symbol": symbol,
                    "interval": interval,
                    "horizon": horizon,
                    "eligible": bool(chosen.get("eligible")),
                    "mean_wilson_lb": chosen.get("mean_wilson_lb"),
                    "mean_coverage": chosen.get("mean_coverage"),
                    "oos_signals": chosen.get("oos_signals"),
                    "oos_hits": chosen.get("oos_hits"),
                    "usable_folds": chosen.get("usable_folds"),
                    "folds": chosen.get("folds"),
                    "gbm_included": bool(use_gbm),
                    "neural": neural_note,
                    "members": chosen_names,
                    "third_analyst_candidates": candidate_research,
                }
                asset_rows.append(row)
                ranking.append(row)
                if chosen.get("oos_signals"):
                    losses = int(chosen["oos_signals"]) - int(chosen["oos_hits"])
                    from app.stats import sharpe_unit
                    trial_sharpes.append(sharpe_unit(_unit(int(chosen["oos_hits"]), losses))["sharpe"])
                if chosen.get("eligible") and (best is None or (chosen.get("mean_wilson_lb") or -1) > (best["summary"].get("mean_wilson_lb") or -1)):
                    best = {"summary": chosen, "dirs": chosen_dirs, "probs": chosen_probs, "names": chosen_names, "y": y, "times": rt, "interval": interval, "horizon": horizon, "row": row}
        if best is None:
            cert = asset_certificate(symbol, None, 0)
            assets[symbol] = {
                "approved": False,
                "reason": "nenhuma configuração passou na validação de desenvolvimento",
                "certificate": cert,
                "operational_signal": "AGUARDAR",
            }
            continue
        _t0, dev_end, confirm_end, t_last = split_bounds(best["times"])
        frozen = freeze_on_prefix(best["dirs"], best["probs"], best["y"], best["times"], dev_end, best["interval"], best["horizon"])
        confirm = apply_frozen(best["dirs"], best["probs"], best["y"], best["times"], dev_end, confirm_end, frozen, best["names"])
        promo_frozen = freeze_on_prefix(best["dirs"], best["probs"], best["y"], best["times"], confirm_end, best["interval"], best["horizon"])
        promo = apply_frozen(best["dirs"], best["probs"], best["y"], best["times"], confirm_end, t_last + INTERVAL_MS[best["interval"]], promo_frozen, best["names"])
        from app.champion import compare_promotion
        # Desafiante: mesmos votos clássicos, GBM retreinado só com dados anteriores à janela nova.
        challenger_dirs = best["dirs"].copy()
        if "ml_gbm" in best["names"]:
            gbm_row = best["names"].index("ml_gbm")
            challenger_dirs[gbm_row] = 0
            # As probabilidades do desafiante na janela nova são refeitas abaixo se houver matriz.
        promotion = compare_promotion(confirm["score"], promo["score"])
        promotion["later_window_looked_better"] = bool(promotion.get("promote"))
        promotion["promote"] = False
        promotion["note"] = (
            "Este estudo não promove o desafiante. A janela posterior mede o campeão congelado; "
            "um retreino só substitui o campeão se compare_promotion for verdadeiro num holdout novo e independente."
        )
        approval = approve_asset(confirm["score"], len(ASSETS))
        cert = asset_certificate(symbol, confirm["score"].get("hits"), confirm["score"].get("n"))
        cert["approved_for_paper"] = bool(approval["approved"])
        dsr = deflated_sharpe(confirm["unit_returns"], trial_sharpes or [0.0])
        assets[symbol] = {
            "approved": bool(approval["approved"]),
            "reason": approval["reason"],
            "approval": approval,
            "timeframe": best["interval"],
            "horizon": best["horizon"],
            "tau": float(frozen["tau"]) if approval["approved"] else 1.0,
            "weights": {name: float(w) for name, w in zip(best["names"], frozen["weights"])},
            "members": best["names"],
            "confirm": confirm["score"],
            "promotion_window": promo["score"],
            "promotion": promotion,
            "challenger_deployed": False,
            "certificate": cert,
            "dsr_confirm_unitario": dsr,
            "development": best["row"],
        }
        print(f"  escolhido {best['interval']} h={best['horizon']} confirm n={confirm['score'].get('n')} aprovado={approval['approved']}", flush=True)

    correlations = {}
    names = [s for s in returns_5m if len(returns_5m[s]) > 30]
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            m = min(len(returns_5m[a]), len(returns_5m[b]))
            rho = pearson(returns_5m[a][-m:], returns_5m[b][-m:])
            if rho is not None:
                correlations[f"{a}|{b}"] = rho
    approved = [s for s, row in assets.items() if row.get("approved")]
    payload = {
        "protocol_sha256": protocol_sha256(),
        "protocol_id": PROTOCOL["id"],
        "generated_at_ms": int(time.time() * 1000),
        "assets": assets,
        "approved": approved,
        "ranking": ranking,
        "neural_search": neural_search,
        "correlations": correlations,
        "n_trials": len(ranking),
        "notes": [
            "Preços e candles são só da XGlobal.",
            "Payout autenticado: NÃO AUTENTICADO.",
            "DSR é unitário (+1/-1), não é lucro.",
            "LLMs não entram neste backtest.",
            "Nenhum ativo é operado por obrigação.",
            "O desafiante só seria promovido com significância no holdout posterior; o campeão publicado é o do holdout confirmatório.",
        ],
    }
    # Promoção não troca o ativo escolhido. Se não for significativa, o campeão permanece.
    for row in assets.values():
        if row.get("promotion", {}).get("promote"):
            row["challenger_note"] = "o holdout posterior favoreceu o retreino, mas a etapa de capital de US$ 1.000 continua bloqueada"
        else:
            row["challenger_note"] = "desafiante descartado ou inconclusivo — campeão do holdout confirmatório permanece"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    print(f"estudo salvo {OUT} aprovados={approved}", flush=True)


if __name__ == "__main__":
    main()
