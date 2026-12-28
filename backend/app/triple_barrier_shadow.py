"""Benchmark sombra paralelo: binária de vencimento fixo vs Triple-Barrier assimétrico.

Estritamente causal: o sinal e o ATR de entrada em t usam somente candles fechados <= t.
Somente candles reais fechados (SYNTHETIC_DATA = PROHIBITED). Custos de execução
ida-e-volta são sempre descontados (maker 0,04%, taker 0,10%); nunca tratados como zero.

Sombra apenas: DECISION=AGUARDAR, REAL_ORDERS=0, custo de infraestrutura R$ 0.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np

from .shadow_learning import SHADOW_ABSTAIN, SHADOW_UP, shadow_predict

MAKER_ROUND_TRIP = 0.0004
TAKER_ROUND_TRIP = 0.0010
TP_ATR_MULT = 1.5
SL_ATR_MULT = 1.0
ATR_WINDOW = 14
BINARY_PAYOUTS = (0.85, 0.88)
BAR_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000}

GOVERNANCE = {
    "shadow_only": True,
    "DECISION": "AGUARDAR",
    "REAL_ORDERS": 0,
    "cost": "R$ 0",
    "SYNTHETIC_DATA": "PROHIBITED",
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
}


def _arrays(candles: Sequence[dict[str, Any]]) -> dict[str, np.ndarray]:
    rows = sorted(candles, key=lambda c: int(c["open_time_ms"]))
    return {
        "t": np.array([int(c["open_time_ms"]) for c in rows], dtype=np.int64),
        "o": np.array([float(c["open"]) for c in rows], dtype=float),
        "h": np.array([float(c["high"]) for c in rows], dtype=float),
        "l": np.array([float(c["low"]) for c in rows], dtype=float),
        "c": np.array([float(c["close"]) for c in rows], dtype=float),
    }


def causal_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, t: np.ndarray, bar_ms: int, window: int = ATR_WINDOW) -> np.ndarray:
    """ATR simples (média dos últimos 'window' true ranges) terminando em t, só com barras <= t.

    NaN quando não há 'window' barras contíguas válidas até t.
    """
    n = len(close)
    atr = np.full(n, np.nan)
    tr = np.full(n, np.nan)
    for i in range(n):
        if i == 0 or (t[i] - t[i - 1]) != bar_ms:
            tr[i] = high[i] - low[i]
        else:
            tr[i] = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
    for i in range(n):
        if i + 1 < window:
            continue
        seg_t = t[i - window + 1 : i + 1]
        if window > 1 and np.any(np.diff(seg_t) != bar_ms):
            continue
        vals = tr[i - window + 1 : i + 1]
        if np.all(np.isfinite(vals)) and np.mean(vals) > 0:
            atr[i] = float(np.mean(vals))
    return atr


def causal_signals(close: np.ndarray, interval: str, predictor: Callable[..., tuple[str, float]] = shadow_predict) -> np.ndarray:
    """Direção do preditor sombra em cada t (+1 CALL, -1 PUT, 0 abstenção), usando closes[:t+1]."""
    n = len(close)
    sig = np.zeros(n, dtype=np.int8)
    closes = [float(x) for x in close]
    for i in range(n):
        d, _p = predictor(closes[: i + 1], interval)
        if d == SHADOW_ABSTAIN:
            sig[i] = 0
        elif d == SHADOW_UP:
            sig[i] = 1
        else:
            sig[i] = -1
    return sig


def binary_outcomes(close: np.ndarray, t: np.ndarray, sig: np.ndarray, horizon: int, bar_ms: int) -> list[dict[str, Any]]:
    n = len(close)
    out = []
    for i in range(n - horizon):
        if sig[i] == 0:
            continue
        if (t[i + horizon] - t[i]) != horizon * bar_ms:
            continue
        move = (close[i + horizon] - close[i]) * sig[i]
        res = "WIN" if move > 0 else ("LOSS" if move < 0 else "TIE")
        out.append({"i": i, "dir": int(sig[i]), "result": res})
    return out


def binary_summary(outcomes: list[dict[str, Any]], payout: float) -> dict[str, Any]:
    wins = sum(1 for o in outcomes if o["result"] == "WIN")
    losses = sum(1 for o in outcomes if o["result"] == "LOSS")
    ties = sum(1 for o in outcomes if o["result"] == "TIE")
    n = len(outcomes)
    pnl = wins * payout - losses
    decided = wins + losses
    return {
        "n": n, "wins": wins, "losses": losses, "ties": ties,
        "hit_rate": round(wins / decided, 6) if decided else None,
        "payout": payout,
        "breakeven": round(1.0 / (1.0 + payout), 6),
        "ev_per_stake": round(pnl / n, 6) if n else None,
        "total_pnl_stake_units": round(pnl, 6),
    }


def triple_barrier_outcomes(
    a: dict[str, np.ndarray],
    sig: np.ndarray,
    atr: np.ndarray,
    horizon: int,
    bar_ms: int,
    tp_mult: float = TP_ATR_MULT,
    sl_mult: float = SL_ATR_MULT,
) -> list[dict[str, Any]]:
    """Rotula cada sinal em t com TP/SL em múltiplos do ATR causal de t e barreira vertical H.

    Entrada no fechamento de t; barreiras verificadas nas barras t+1..t+H.
    Se TP e SL são tocados na mesma barra, ordem intrabar desconhecida -> AMBIGUOUS,
    contabilizado conservadoramente como SL. Timeout sai no fechamento de t+H.
    """
    n = len(a["c"])
    out = []
    for i in range(n - horizon):
        if sig[i] == 0 or not math.isfinite(atr[i]):
            continue
        if (t_ok := (a["t"][i + horizon] - a["t"][i])) != horizon * bar_ms:
            continue
        entry = a["c"][i]
        d = int(sig[i])
        tp_dist = tp_mult * atr[i]
        sl_dist = sl_mult * atr[i]
        tp = entry + d * tp_dist
        sl = entry - d * sl_dist
        label = None
        gross = None
        exit_k = horizon
        for k in range(1, horizon + 1):
            hi, lo = a["h"][i + k], a["l"][i + k]
            hit_tp = hi >= tp if d > 0 else lo <= tp
            hit_sl = lo <= sl if d > 0 else hi >= sl
            if hit_tp and hit_sl:
                label, gross, exit_k = "AMBIGUOUS", -sl_dist / entry, k
                break
            if hit_tp:
                label, gross, exit_k = "TP", tp_dist / entry, k
                break
            if hit_sl:
                label, gross, exit_k = "SL", -sl_dist / entry, k
                break
        if label is None:
            gross = d * (a["c"][i + horizon] - entry) / entry
            label = "TIMEOUT"
        out.append({
            "i": i, "dir": d, "label": label, "gross_return": float(gross),
            "sl_frac": float(sl_dist / entry), "exit_k": exit_k,
        })
    return out


def triple_barrier_summary(outcomes: list[dict[str, Any]], cost_round_trip: float) -> dict[str, Any]:
    n = len(outcomes)
    counts = {k: sum(1 for o in outcomes if o["label"] == k) for k in ("TP", "SL", "TIMEOUT", "AMBIGUOUS")}
    if n == 0:
        return {"n": 0, "counts": counts, "cost_round_trip": cost_round_trip}
    gross = np.array([o["gross_return"] for o in outcomes])
    net = gross - cost_round_trip
    net_r = np.array([(o["gross_return"] - cost_round_trip) / o["sl_frac"] for o in outcomes])
    gross_r = np.array([o["gross_return"] / o["sl_frac"] for o in outcomes])
    tp_before_sl = counts["TP"]
    resolved = counts["TP"] + counts["SL"] + counts["AMBIGUOUS"]
    return {
        "n": n,
        "counts": counts,
        "tp_before_sl_rate_resolved": round(tp_before_sl / resolved, 6) if resolved else None,
        "net_win_rate": round(float(np.mean(net > 0)), 6),
        "cost_round_trip": cost_round_trip,
        "gross_ev_return": round(float(np.mean(gross)), 8),
        "net_ev_return": round(float(np.mean(net)), 8),
        "net_ev_bps": round(float(np.mean(net)) * 1e4, 4),
        "gross_ev_R": round(float(np.mean(gross_r)), 6),
        "net_ev_R": round(float(np.mean(net_r)), 6),
        "avg_sl_bps": round(float(np.mean([o["sl_frac"] for o in outcomes])) * 1e4, 4),
        "total_net_return": round(float(np.sum(net)), 8),
    }


def evaluate_series(
    candles: Sequence[dict[str, Any]],
    interval: str,
    horizons: Sequence[int] = (1, 3),
    predictor: Callable[..., tuple[str, float]] = shadow_predict,
) -> dict[str, Any]:
    bar_ms = BAR_MS[interval]
    a = _arrays(candles)
    sig = causal_signals(a["c"], interval, predictor)
    atr = causal_atr(a["h"], a["l"], a["c"], a["t"], bar_ms)
    res: dict[str, Any] = {"candles": int(len(a["c"])), "signals": int(np.sum(sig != 0)), "by_horizon": {}}
    for h in horizons:
        b = binary_outcomes(a["c"], a["t"], sig, h, bar_ms)
        tb = triple_barrier_outcomes(a, sig, atr, h, bar_ms)
        # Comparação pareada: mesmos sinais com ATR disponível e janela contígua.
        tb_idx = {o["i"] for o in tb}
        b_paired = [o for o in b if o["i"] in tb_idx]
        res["by_horizon"][f"H{h}"] = {
            "binary": {f"payout_{int(p*100)}": binary_summary(b_paired, p) for p in BINARY_PAYOUTS},
            "triple_barrier": {
                "maker": triple_barrier_summary(tb, MAKER_ROUND_TRIP),
                "taker": triple_barrier_summary(tb, TAKER_ROUND_TRIP),
                "zero_cost_reference_only": triple_barrier_summary(tb, 0.0),
            },
            "by_direction": {
                dname: {
                    "binary_payout_85": binary_summary([o for o in b_paired if o["dir"] == dv], 0.85),
                    "tb_taker": triple_barrier_summary([o for o in tb if o["dir"] == dv], TAKER_ROUND_TRIP),
                }
                for dname, dv in (("CALL", 1), ("PUT", -1))
            },
        }
    return res


def future_perturbation_max_diff(candles: Sequence[dict[str, Any]], interval: str, cut_fraction: float = 0.6) -> float:
    """Perturba todos os candles após o corte e mede a maior mudança em sinal/ATR até o corte."""
    bar_ms = BAR_MS[interval]
    a = _arrays(candles)
    n = len(a["c"])
    cut = int(n * cut_fraction)
    sig0 = causal_signals(a["c"], interval)
    atr0 = causal_atr(a["h"], a["l"], a["c"], a["t"], bar_ms)
    rows = sorted(candles, key=lambda c: int(c["open_time_ms"]))
    pert = []
    for j, c in enumerate(rows):
        c2 = dict(c)
        if j > cut:
            f = 1.0 + 0.05 * (1 if j % 2 == 0 else -1)
            for k in ("open", "high", "low", "close"):
                c2[k] = float(c[k]) * f
            c2["high"] = max(c2["high"], c2["open"], c2["close"])
            c2["low"] = min(c2["low"], c2["open"], c2["close"])
        pert.append(c2)
    b = _arrays(pert)
    sig1 = causal_signals(b["c"], interval)
    atr1 = causal_atr(b["h"], b["l"], b["c"], b["t"], bar_ms)
    d_sig = float(np.max(np.abs(sig0[: cut + 1].astype(float) - sig1[: cut + 1].astype(float)))) if cut >= 0 else 0.0
    x0, x1 = atr0[: cut + 1], atr1[: cut + 1]
    both_nan = np.isnan(x0) & np.isnan(x1)
    d_atr = np.abs(np.where(both_nan, 0.0, x0 - x1))
    d_atr_v = float(np.nanmax(d_atr)) if d_atr.size and not np.all(np.isnan(d_atr)) else 0.0
    if np.any(np.isnan(x0) != np.isnan(x1)):
        d_atr_v = max(d_atr_v, 1.0)
    return max(d_sig, d_atr_v)


def run_benchmark(path: str | Path, horizons: Sequence[int] = (1, 3)) -> dict[str, Any]:
    data = json.loads(Path(path).read_text())
    candles = data["candles"]
    report: dict[str, Any] = {
        **GOVERNANCE,
        "source_file": str(path),
        "source": data.get("source"),
        "domain": "CRYPTO_SPOT",
        "note": "CRYPTO_SPOT evidence NEVER transfers to XGLOBAL_OTC.",
        "signal": "shadow_predict (preditor sombra atual da main: 1m momentum+rev5; 5m/15m reversão causal)",
        "tp_atr_mult": TP_ATR_MULT, "sl_atr_mult": SL_ATR_MULT, "atr_window": ATR_WINDOW,
        "series": {}, "by_interval": {}, "causality": {},
    }
    total = 0
    pooled: dict[str, dict[str, list]] = {}
    for sym, by_itv in candles.items():
        for itv, rows in by_itv.items():
            total += len(rows)
            key = f"{sym}|{itv}"
            report["series"][key] = evaluate_series(rows, itv, horizons)
            report["causality"][key] = future_perturbation_max_diff(rows, itv)
            pooled.setdefault(itv, {"rows": []})["rows"].append((rows, itv))
    report["total_candles"] = total
    report["causality_max_diff"] = max(report["causality"].values()) if report["causality"] else None
    # Agregado por timeframe: soma dos resultados por série (mesmos sinais)
    for itv in pooled:
        agg: dict[str, Any] = {}
        for h in horizons:
            hk = f"H{h}"
            b_all: list = []
            tb_all: list = []
            for sym, by_itv in candles.items():
                rows = by_itv.get(itv)
                if not rows:
                    continue
                bar_ms = BAR_MS[itv]
                a = _arrays(rows)
                sig = causal_signals(a["c"], itv)
                atr = causal_atr(a["h"], a["l"], a["c"], a["t"], bar_ms)
                tb = triple_barrier_outcomes(a, sig, atr, h, bar_ms)
                idx = {o["i"] for o in tb}
                b_all += [o for o in binary_outcomes(a["c"], a["t"], sig, h, bar_ms) if o["i"] in idx]
                tb_all += tb
            agg[hk] = {
                "binary": {f"payout_{int(p*100)}": binary_summary(b_all, p) for p in BINARY_PAYOUTS},
                "triple_barrier": {
                    "maker": triple_barrier_summary(tb_all, MAKER_ROUND_TRIP),
                    "taker": triple_barrier_summary(tb_all, TAKER_ROUND_TRIP),
                    "zero_cost_reference_only": triple_barrier_summary(tb_all, 0.0),
                },
                "by_direction": {
                    dn: {
                        "binary_payout_85": binary_summary([o for o in b_all if o["dir"] == dv], 0.85),
                        "binary_payout_88": binary_summary([o for o in b_all if o["dir"] == dv], 0.88),
                        "tb_maker": triple_barrier_summary([o for o in tb_all if o["dir"] == dv], MAKER_ROUND_TRIP),
                        "tb_taker": triple_barrier_summary([o for o in tb_all if o["dir"] == dv], TAKER_ROUND_TRIP),
                    }
                    for dn, dv in (("CALL", 1), ("PUT", -1))
                },
            }
        report["by_interval"][itv] = agg
    return report


if __name__ == "__main__":
    import sys
    src = sys.argv[1] if len(sys.argv) > 1 else "/workspace/gb156-forensic/real_candles.json"
    rep = run_benchmark(src)
    out = sys.argv[2] if len(sys.argv) > 2 else None
    txt = json.dumps(rep, indent=2, default=str)
    if out:
        Path(out).write_text(txt)
    print(json.dumps({"total_candles": rep["total_candles"], "causality_max_diff": rep["causality_max_diff"], "by_interval": rep["by_interval"]}, indent=2))
