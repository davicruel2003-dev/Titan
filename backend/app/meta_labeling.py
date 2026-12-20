"""Meta-Labeling + Confluência MTF (1m/5m/15m) + Detector de Regime + Trava de Certificação Estatística.

Integrado ao pipeline ao vivo do TITAN VISION AI (baseado no laboratório GB-54).

Governança estrita:
- XGLOBAL_ONLY = "ACTIVE" (apenas velas reais da XGlobal)
- EXTERNAL_FALLBACKS_DISABLED = True
- SYNTHETIC_DATA = "PROHIBITED"
- REAL_ORDERS = 0 / LIVE_EXECUTION = "DISABLED"
- MARTINGALE = "1.0x_HARD_BLOCKED"
- HOLDOUT = "FROZEN_AND_UNTOUCHED"
- Selo estatístico honesto: "INCONCLUSIVO — NÃO CERTIFICADO"
- Estritamente causal (zero lookahead): toda normalização, quantil, modelo e backtest usa
  apenas barras fechadas estritamente anteriores ao instante de decisão.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from .auto_paper import ASSUMED_PAYOUT_LABEL, ASSUMED_PAYOUT_RATE
from .safety import (
    EXTERNAL_FALLBACKS_DISABLED,
    LIVE_EXECUTION,
    MARTINGALE,
    REAL_ORDERS,
    SYNTHETIC_DATA,
    XGLOBAL_ONLY,
)

HOLDOUT = "FROZEN_AND_UNTOUCHED"
STATISTICAL_SEAL = "INCONCLUSIVO — NÃO CERTIFICADO"
PAYOUT_SEAL = ASSUMED_PAYOUT_LABEL
BRT_OFFSET_MS = -3 * 3_600_000
MTF_INTERVALS = ("1m", "5m", "15m")
MIN_CONSENSUS = 0.55
MIN_CERT_SAMPLES = 12


def _extract_ohlc(frames: Sequence[Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extrai arrays (t, open, high, low, close) de Candle ou dict, preservando ordem causal."""
    if not frames:
        empty = np.zeros(0, dtype=np.float64)
        return np.zeros(0, dtype=np.int64), empty, empty, empty, empty
    ts, op, hi, lo, cl = [], [], [], [], []
    for f in frames:
        if isinstance(f, dict):
            ts.append(int(f.get("open_time_ms") or f.get("time_ms") or 0))
            op.append(float(f["open"]))
            hi.append(float(f["high"]))
            lo.append(float(f["low"]))
            cl.append(float(f["close"]))
        else:
            ts.append(int(getattr(f, "open_time_ms", 0)))
            op.append(float(f.open))
            hi.append(float(f.high))
            lo.append(float(f.low))
            cl.append(float(f.close))
    return (
        np.asarray(ts, dtype=np.int64),
        np.asarray(op, dtype=np.float64),
        np.asarray(hi, dtype=np.float64),
        np.asarray(lo, dtype=np.float64),
        np.asarray(cl, dtype=np.float64),
    )


def _causal_ema(arr: np.ndarray, period: int) -> np.ndarray:
    n = len(arr)
    out = np.zeros(n, dtype=np.float64)
    if n == 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[0] = float(arr[0])
    for i in range(1, n):
        out[i] = alpha * float(arr[i]) + (1.0 - alpha) * out[i - 1]
    return out


def _causal_rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(close)
    out = np.full(n, 50.0, dtype=np.float64)
    if n < 2:
        return out
    diff = np.diff(close, prepend=close[0])
    gain = np.maximum(diff, 0.0)
    loss = np.maximum(-diff, 0.0)
    avg_g = _causal_ema(gain, period)
    avg_l = _causal_ema(loss, period)
    for i in range(1, n):
        if avg_l[i] <= 1e-12:
            out[i] = 100.0 if avg_g[i] > 1e-12 else 50.0
        else:
            rs = avg_g[i] / avg_l[i]
            out[i] = 100.0 - (100.0 / (1.0 + rs))
    return out


def _causal_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(close)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    tr = np.zeros(n, dtype=np.float64)
    tr[0] = max(float(high[0] - low[0]), 1e-12)
    for i in range(1, n):
        hl = float(high[i] - low[i])
        hc = abs(float(high[i] - close[i - 1]))
        lc = abs(float(low[i] - close[i - 1]))
        tr[i] = max(hl, hc, lc, 1e-12)
    return _causal_ema(tr, period)


def _causal_cusum_series(close: np.ndarray, k_drift: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    """CUSUM simétrico estritamente causal e volatilidade rolling de 20 barras."""
    n = len(close)
    lr = np.zeros(n, dtype=np.float64)
    if n > 1:
        lr[1:] = np.log(np.maximum(close[1:], 1e-12) / np.maximum(close[:-1], 1e-12))
    vol = np.zeros(n, dtype=np.float64)
    for i in range(n):
        w = lr[max(0, i - 19): i + 1]
        vol[i] = float(np.std(w))
    s_pos = 0.0
    s_neg = 0.0
    mag = np.zeros(n, dtype=np.float64)
    for i in range(1, n):
        sig = max(vol[i], 1e-8)
        z = float(np.clip(lr[i] / sig, -8.0, 8.0))
        s_pos = max(0.0, s_pos + z - k_drift)
        s_neg = min(0.0, s_neg + z + k_drift)
        mag[i] = max(s_pos, -s_neg)
    return mag, vol


def _side_sign(direction: str | None) -> int:
    text = str(direction or "").strip().upper()
    if text in ("COMPRA", "BUY", "CALL", "UP"):
        return 1
    if text in ("VENDA", "SELL", "PUT", "DOWN"):
        return -1
    return 0


def compute_mtf_confluence(
    frames_by_tf: dict[str, Sequence[Any]],
    direction: str | None,
) -> dict[str, Any]:
    """Confluência multi-timeframe (1m/5m/15m) estritamente causal em velas fechadas XGlobal."""
    sign = _side_sign(direction)
    by_tf: dict[str, float] = {}
    tfs_used: list[str] = []
    for tf in MTF_INTERVALS:
        frames = frames_by_tf.get(tf) or []
        _t, _o, _h, _l, close = _extract_ohlc(frames)
        if len(close) < 6:
            continue
        ema_f = _causal_ema(close, 5)
        ema_s = _causal_ema(close, 15)
        diff = float(ema_f[-1] - ema_s[-1])
        ret3 = float((close[-1] - close[-4]) / max(close[-4], 1e-12)) if len(close) >= 4 else 0.0
        tf_dir = 0.0
        if abs(diff) > 1e-12:
            tf_dir = 1.0 if diff > 0 else -1.0
        elif abs(ret3) > 1e-12:
            tf_dir = 1.0 if ret3 > 0 else -1.0
        by_tf[tf] = float(tf_dir * sign) if sign != 0 else float(tf_dir)
        tfs_used.append(tf)

    if not tfs_used:
        return {
            "mtf_score": 0.0,
            "mtf_n_conflict": 0,
            "mtf_by_tf": {},
            "tfs_used": [],
            "mtf_state": "WARMUP",
        }

    vals = [by_tf[tf] for tf in tfs_used]
    score = float(sum(vals) / len(vals))
    n_conflict = int(sum(1 for v in vals if v < 0))
    if sign == 0:
        state = "NEUTRAL"
    elif score >= 0.5:
        state = "ALIGNED"
    elif score < 0.0 or n_conflict >= 2:
        state = "CONFLICT"
    else:
        state = "NEUTRAL"

    return {
        "mtf_score": round(score, 4),
        "mtf_n_conflict": n_conflict,
        "mtf_by_tf": {k: round(v, 4) for k, v in by_tf.items()},
        "tfs_used": tfs_used,
        "mtf_state": state,
    }


def detect_regime_change(
    frames: Sequence[Any],
    direction: str | None,
) -> dict[str, Any]:
    """Detector causal de mudança de regime: CUSUM, pavio adverso, razão ATR e chop/lateralidade."""
    _t, open_, high, low, close = _extract_ohlc(frames)
    n = len(close)
    if n < 15:
        return {
            "regime_state": "WARMUP",
            "cusum_mag": 0.0,
            "cusum_threshold": 3.5,
            "adverse_wick": 0.0,
            "wick_threshold": 0.68,
            "atr_ratio": 1.0,
            "range_ratio": 1.0,
            "body_ratio": 0.5,
            "chop_ratio": 0.0,
            "regime_veto": False,
            "reason": None,
        }

    sign = _side_sign(direction)
    cusum_all, _vol_all = _causal_cusum_series(close)
    atr14_all = _causal_atr(high, low, close, 14)
    atr50_all = _causal_atr(high, low, close, min(50, max(15, n)))

    bar_range = max(float(high[-1] - low[-1]), 1e-12)
    upper_wick = float(high[-1] - max(open_[-1], close[-1])) / bar_range
    lower_wick = float(min(open_[-1], close[-1]) - low[-1]) / bar_range
    body_ratio = abs(float(close[-1] - open_[-1])) / bar_range
    if sign > 0:
        adverse_wick = upper_wick
    elif sign < 0:
        adverse_wick = lower_wick
    else:
        adverse_wick = max(upper_wick, lower_wick)

    atr14 = max(float(atr14_all[-1]), 1e-12)
    atr50 = max(float(atr50_all[-1]), 1e-12)
    atr_ratio = float(atr14 / atr50)
    range_ratio = float(bar_range / atr14)
    cusum_mag = float(cusum_all[-1])

    # Chop / lateralidade: proporção de reversões de sinal nos últimos 10 candles
    diffs = np.diff(close[max(0, n - 11): n])
    signs = np.sign(diffs)
    non_zero = signs[signs != 0]
    if len(non_zero) >= 4:
        flips = int(np.sum(non_zero[1:] * non_zero[:-1] < 0))
        chop_ratio = float(flips / (len(non_zero) - 1))
    else:
        chop_ratio = 0.0

    # Quantis estritamente causais na janela histórica (< barra atual)
    hist_cusum = cusum_all[:-1]
    hist_ranges = np.maximum(high[:-1] - low[:-1], 1e-12)
    hist_uw = (high[:-1] - np.maximum(open_[:-1], close[:-1])) / hist_ranges
    hist_lw = (np.minimum(open_[:-1], close[:-1]) - low[:-1]) / hist_ranges
    hist_w = hist_uw if sign > 0 else (hist_lw if sign < 0 else np.maximum(hist_uw, hist_lw))

    cusum_thr = max(3.5, float(np.quantile(hist_cusum, 0.92))) if len(hist_cusum) >= 20 else 4.0
    wick_thr = max(0.68, float(np.quantile(hist_w, 0.90))) if len(hist_w) >= 20 else 0.72

    regime_state = "STABLE"
    regime_veto = False
    reason = None

    if cusum_mag > cusum_thr and atr_ratio > 1.25:
        regime_state = "CUSUM_SHOCK"
        regime_veto = True
        reason = f"META_VETO: choque de regime CUSUM ({cusum_mag:.2f} > {cusum_thr:.2f}, ATRx={atr_ratio:.2f})"
    elif adverse_wick > wick_thr and (range_ratio >= 1.1 or atr_ratio >= 1.2):
        regime_state = "WICK_EXHAUSTION"
        regime_veto = True
        reason = f"META_VETO: exaustão de pavio adverso ({adverse_wick:.2f} > {wick_thr:.2f})"
    elif atr_ratio > 1.85:
        regime_state = "VOLATILE_SHIFT"
        regime_veto = True
        reason = f"META_VETO: mudança brusca de volatilidade (ATRx={atr_ratio:.2f})"
    elif range_ratio < 0.22 and body_ratio < 0.15:
        regime_state = "CHOP_FLAT"
        regime_veto = True
        reason = "META_VETO: vela morta/lateralizada sem impulso"
    elif chop_ratio >= 0.78 and body_ratio < 0.35:
        regime_state = "CHOP_FLAT"
        regime_veto = True
        reason = f"META_VETO: mercado serrilhado/chop ({chop_ratio:.2f})"

    return {
        "regime_state": regime_state,
        "cusum_mag": round(cusum_mag, 4),
        "cusum_threshold": round(cusum_thr, 4),
        "adverse_wick": round(adverse_wick, 4),
        "wick_threshold": round(wick_thr, 4),
        "atr_ratio": round(atr_ratio, 4),
        "range_ratio": round(range_ratio, 4),
        "body_ratio": round(body_ratio, 4),
        "chop_ratio": round(chop_ratio, 4),
        "regime_veto": regime_veto,
        "reason": reason,
    }


def _recent_trade_stats(settled_trades: Sequence[dict], symbol: str, now_ms: int) -> tuple[float, float]:
    """Win-rate recente (últimas 10) e streak causal (apenas closed_at_ms <= now_ms)."""
    rows = [
        t for t in settled_trades
        if t.get("symbol") == symbol
        and t.get("result") in ("WIN", "LOSS")
        and int(t.get("closed_at_ms") or 0) <= int(now_ms)
    ]
    rows.sort(key=lambda t: (int(t.get("closed_at_ms") or 0), int(t.get("id") or 0)))
    if not rows:
        return 0.50, 0.0
    wins = [1.0 if t["result"] == "WIN" else 0.0 for t in rows[-10:]]
    rec_wr = float(sum(wins) / len(wins)) if len(wins) >= 3 else 0.50
    last = wins[-1]
    streak = 0
    for w in reversed(wins[-5:]):
        if w == last:
            streak += 1
        else:
            break
    return rec_wr, float(streak if last > 0.5 else -streak)


def _fit_online_meta_prob(
    frames: Sequence[Any],
    direction: str,
    mtf_score: float,
    rec_wr: float,
    streak: float,
    now_ms: int,
) -> tuple[float | None, bool]:
    """Treina LogisticRegression L2 causal em barras históricas fechadas (< n-1, zero lookahead)."""
    ts, open_, high, low, close = _extract_ohlc(frames)
    n = len(close)
    if n < 45:
        return None, True

    ema5 = _causal_ema(close, 5)
    ema15 = _causal_ema(close, 15)
    rsi14 = _causal_rsi(close, 14)
    atr14 = _causal_atr(high, low, close, 14)
    atr50 = _causal_atr(high, low, close, min(50, n))
    cusum, vol = _causal_cusum_series(close)
    lr = np.zeros(n, dtype=np.float64)
    lr[1:] = np.log(np.maximum(close[1:], 1e-12) / np.maximum(close[:-1], 1e-12))

    # Construir amostras causais i in [18 .. n-3], rótulo em i+1 (estritamente < barra atual n-1)
    X_rows = []
    y_rows = []
    for i in range(18, n - 2):
        s_i = 1 if ema5[i] > ema15[i] else (-1 if ema5[i] < ema15[i] else 0)
        if s_i == 0:
            continue
        br = max(float(high[i] - low[i]), 1e-12)
        uw = float(high[i] - max(open_[i], close[i])) / br
        lw = float(min(open_[i], close[i]) - low[i]) / br
        adv_w = uw if s_i > 0 else lw
        body = abs(float(close[i] - open_[i])) / br
        a14 = max(float(atr14[i]), 1e-12)
        a50 = max(float(atr50[i]), 1e-12)
        r1 = s_i * float(np.clip(lr[i] / max(float(vol[i]), 1e-8), -6.0, 6.0))
        r3 = s_i * float(np.clip((close[i] - close[max(0, i - 3)]) / (a14 * math.sqrt(3.0)), -6.0, 6.0))
        rsi_al = s_i * ((float(rsi14[i]) - 50.0) / 50.0)
        hr = float(((int(ts[i]) + BRT_OFFSET_MS) // 3_600_000) % 24)
        X_rows.append([
            float(cusum[i]),
            adv_w,
            body,
            a14 / a50,
            br / a14,
            r1,
            r3,
            rsi_al,
            math.sin(2.0 * math.pi * hr / 24.0),
            math.cos(2.0 * math.pi * hr / 24.0),
        ])
        nxt = float(close[i + 1] - close[i])
        won = 1 if ((s_i > 0 and nxt > 0) or (s_i < 0 and nxt < 0)) else 0
        y_rows.append(won)

    if len(y_rows) < 20 or len(set(y_rows)) < 2:
        return None, True

    X_tr = np.nan_to_num(np.asarray(X_rows, dtype=np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    y_tr = np.asarray(y_rows, dtype=np.int64)

    scaler = StandardScaler().fit(X_tr)
    clf = LogisticRegression(C=0.2, max_iter=300, random_state=42)
    clf.fit(scaler.transform(X_tr), y_tr)

    # Feature vector na barra atual n-1 (estritamente causal)
    idx = n - 1
    sign = _side_sign(direction)
    br = max(float(high[idx] - low[idx]), 1e-12)
    uw = float(high[idx] - max(open_[idx], close[idx])) / br
    lw = float(min(open_[idx], close[idx]) - low[idx]) / br
    adv_w = uw if sign > 0 else lw
    body = abs(float(close[idx] - open_[idx])) / br
    a14 = max(float(atr14[idx]), 1e-12)
    a50 = max(float(atr50[idx]), 1e-12)
    r1 = sign * float(np.clip(lr[idx] / max(float(vol[idx]), 1e-8), -6.0, 6.0))
    r3 = sign * float(np.clip((close[idx] - close[max(0, idx - 3)]) / (a14 * math.sqrt(3.0)), -6.0, 6.0))
    rsi_al = sign * ((float(rsi14[idx]) - 50.0) / 50.0)
    hr = float(((int(now_ms) + BRT_OFFSET_MS) // 3_600_000) % 24)
    x_now = np.nan_to_num(
        np.asarray([[float(cusum[idx]), adv_w, body, a14 / a50, br / a14, r1, r3, rsi_al, math.sin(2.0 * math.pi * hr / 24.0), math.cos(2.0 * math.pi * hr / 24.0)]], dtype=np.float64),
        nan=0.0,
        posinf=0.0,
        neginf=0.0,
    )
    prob = float(clf.predict_proba(scaler.transform(x_now))[0, 1])
    # Ajuste suave de confluência MTF e streak recente
    prob = float(np.clip(prob + 0.04 * mtf_score + 0.03 * (rec_wr - 0.50) + 0.008 * streak, 0.01, 0.99))
    return prob, False


def evaluate_meta_label(
    *,
    symbol: str,
    direction: str | None,
    frames_by_tf: dict[str, Sequence[Any]],
    primary_interval: str = "1m",
    settled_trades: Sequence[dict] = (),
    now_ms: int = 0,
    primary_prob: float | None = None,
    consensus: float | None = None,
    payout: float = ASSUMED_PAYOUT_RATE,
) -> dict[str, Any]:
    """Segundo estágio de decisão (Meta-Labeling + MTF 1m/5m/15m + Regime-Change).

    Retorna ENTER apenas quando confluência MTF, regime e score de meta-labeling aprovam.
    Em caso de dúvida ou ruído, veta com razão clara para o TITAN aguardar (AGUARDAR).
    """
    sign = _side_sign(direction)
    mtf = compute_mtf_confluence(frames_by_tf, direction)
    primary_frames = frames_by_tf.get(primary_interval) or frames_by_tf.get("1m") or []
    regime = detect_regime_change(primary_frames, direction)
    rec_wr, streak = _recent_trade_stats(settled_trades, symbol, now_ms)

    breakeven = 1.0 / (1.0 + float(payout))
    meta_threshold = round(max(0.54, breakeven), 4)

    if sign == 0:
        return {
            "meta_decision": "HOLD",
            "meta_label_score": 0.50,
            "meta_threshold": meta_threshold,
            "mtf_confluence": mtf,
            "regime_state": regime["regime_state"],
            "regime_details": regime,
            "reason": "AGUARDAR: sem direção candidata",
            "warmup": len(primary_frames) < 45,
            "statistical_seal": STATISTICAL_SEAL,
            "payout_seal": PAYOUT_SEAL,
        }

    model_prob, warmup = _fit_online_meta_prob(primary_frames, direction or "", mtf["mtf_score"], rec_wr, streak, now_ms)
    base_p = float(primary_prob) if primary_prob is not None else 0.55
    base_p = max(base_p, 1.0 - base_p) if primary_prob is not None else 0.55

    if model_prob is not None:
        score = float(np.clip(0.60 * model_prob + 0.40 * base_p, 0.01, 0.99))
    else:
        # Warm-up gracioso: combina probabilidade primária + confluência MTF + penalidade de pavio/chop
        penalty = 0.06 * regime["adverse_wick"] + 0.05 * regime["chop_ratio"]
        score = float(np.clip(base_p + 0.05 * mtf["mtf_score"] - penalty, 0.01, 0.99))

    # Portões de veto em ordem de prioridade (paciência / anti-loss)
    if regime["regime_veto"]:
        decision = "VETO"
        reason = regime["reason"] or f"META_VETO: regime instável ({regime['regime_state']})"
    elif len(mtf["tfs_used"]) >= 2 and (mtf["mtf_score"] < 0.0 or mtf["mtf_state"] == "CONFLICT"):
        decision = "VETO"
        reason = f"META_VETO: conflito MTF 1m/5m/15m (score={mtf['mtf_score']:+.2f})"
    elif consensus is not None and float(consensus) < MIN_CONSENSUS:
        decision = "VETO"
        reason = f"META_VETO: consenso baixo ({float(consensus):.2f} < {MIN_CONSENSUS:.2f}) — aguardar"
    elif score < meta_threshold:
        decision = "VETO"
        reason = f"META_VETO: score meta-labeling abaixo do corte ({score:.2f} < {meta_threshold:.2f})"
    else:
        decision = "ENTER"
        reason = f"META_ENTER: score={score:.2f}, MTF={mtf['mtf_state']}, regime={regime['regime_state']}"

    return {
        "meta_decision": decision,
        "meta_label_score": round(score, 4),
        "meta_threshold": meta_threshold,
        "mtf_confluence": mtf,
        "regime_state": regime["regime_state"],
        "regime_details": regime,
        "reason": reason,
        "warmup": warmup,
        "statistical_seal": STATISTICAL_SEAL,
        "payout_seal": PAYOUT_SEAL,
    }


def evaluate_certification_lock(
    *,
    symbol: str,
    timeframe: str,
    frames: Sequence[Any],
    payout: float = ASSUMED_PAYOUT_RATE,
    min_samples: int = MIN_CERT_SAMPLES,
) -> dict[str, Any]:
    """Trava de Certificação Estatística (Expectativa Positiva) por (ativo, timeframe).

    Avalia estritamente em velas reais fechadas da XGlobal (< barra atual, zero lookahead,
    zero dados sintéticos, sem tocar o holdout congelado).
    Se a expectativa histórica não for claramente positiva (EV > 0 com guarda de amostra),
    veta a entrada com CERT_LOCK.
    """
    _t, _o, _h, _l, close = _extract_ohlc(frames)
    n = len(close)
    if n < 20:
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "certified_positive": False,
            "backtest_expectancy": None,
            "backtest_win_rate": None,
            "backtest_samples": 0,
            "min_samples": int(min_samples),
            "veto_reason": f"CERT_LOCK: expectativa não positiva em {symbol} {timeframe} (amostra insuficiente n=0 < {min_samples})",
            "statistical_seal": STATISTICAL_SEAL,
            "payout_seal": PAYOUT_SEAL,
            "xglobal_only": XGLOBAL_ONLY,
            "synthetic_data": SYNTHETIC_DATA,
            "holdout": HOLDOUT,
        }

    ema5 = _causal_ema(close, 5)
    ema15 = _causal_ema(close, 15)
    rsi14 = _causal_rsi(close, 14)

    wins = 0
    total = 0
    # Estritamente causal: decide em i, avalia em i+1, com i+1 <= n-2 (nunca usa barra atual n-1)
    for i in range(15, n - 2):
        if ema5[i] > ema15[i] and rsi14[i] >= 50.0:
            side = 1
        elif ema5[i] < ema15[i] and rsi14[i] <= 50.0:
            side = -1
        else:
            continue
        diff = float(close[i + 1] - close[i])
        total += 1
        # Regra conservadora tie_loss (empate conta como perda, igual ao GB-54)
        if (side > 0 and diff > 0) or (side < 0 and diff < 0):
            wins += 1

    if total < int(min_samples):
        wr = (wins / total) if total > 0 else None
        ev = (wr * float(payout) - (1.0 - wr)) if wr is not None else None
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "certified_positive": False,
            "backtest_expectancy": None if ev is None else round(ev, 4),
            "backtest_win_rate": None if wr is None else round(wr, 4),
            "backtest_samples": total,
            "min_samples": int(min_samples),
            "veto_reason": f"CERT_LOCK: expectativa não positiva em {symbol} {timeframe} (amostra n={total} < {min_samples})",
            "statistical_seal": STATISTICAL_SEAL,
            "payout_seal": PAYOUT_SEAL,
            "xglobal_only": XGLOBAL_ONLY,
            "synthetic_data": SYNTHETIC_DATA,
            "holdout": HOLDOUT,
        }

    wr = float(wins / total)
    ev = float(wr * float(payout) - (1.0 - wr))
    passed = ev > 0.0
    veto_reason = None if passed else f"CERT_LOCK: expectativa não positiva em {symbol} {timeframe} (EV={ev:+.4f}, WR={wr * 100:.1f}%, n={total})"
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "certified_positive": passed,
        "backtest_expectancy": round(ev, 4),
        "backtest_win_rate": round(wr, 4),
        "backtest_samples": total,
        "min_samples": int(min_samples),
        "veto_reason": veto_reason,
        "statistical_seal": STATISTICAL_SEAL,
        "payout_seal": PAYOUT_SEAL,
        "xglobal_only": XGLOBAL_ONLY,
        "synthetic_data": SYNTHETIC_DATA,
        "holdout": HOLDOUT,
    }


def governance_snapshot() -> dict[str, Any]:
    return {
        "XGLOBAL_ONLY": XGLOBAL_ONLY,
        "EXTERNAL_FALLBACKS_DISABLED": EXTERNAL_FALLBACKS_DISABLED,
        "SYNTHETIC_DATA": SYNTHETIC_DATA,
        "REAL_ORDERS": REAL_ORDERS,
        "LIVE_EXECUTION": LIVE_EXECUTION,
        "MARTINGALE": MARTINGALE,
        "HOLDOUT": HOLDOUT,
        "statistical_seal": STATISTICAL_SEAL,
        "payout_seal": PAYOUT_SEAL,
    }
