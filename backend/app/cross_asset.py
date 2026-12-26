"""Motor causal Cross-Asset para os 10 ativos XGlobal OTC (Ciclo 3).

Regras estritas de causalidade:
- Alinha timestamps exclusivamente em candles efetivamente fechados (peer_close_ms <= target_close_ms).
- Nunca utiliza candles ainda abertos (complete=False ou close_ms > target_close_ms).
- Isola lacunas temporais (retornos e estatísticas móveis só usam barras contíguas).
- Mutar a barra t+1 de qualquer par peer jamais altera qualquer feature no instante <= t.
"""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np

XGLOBAL_ASSETS: tuple[str, ...] = (
    "BTCUSDT.OTC",
    "ETHUSDT.OTC",
    "SOLUSDT.OTC",
    "ADAUSDT.OTC",
    "XRPUSDT.OTC",
    "EURUSD.OTC",
    "GBPUSD.OTC",
    "USDJPY.OTC",
    "EURGBP.OTC",
    "GOOGLUSDT.OTC",
)

# Pares primário/secundário com sinal direcional esperado (+1 mesma direção, -1 inversa USD)
PEER_RELATIONS: dict[str, dict[str, Any]] = {
    "BTCUSDT.OTC": {
        "primary": ("ETHUSDT.OTC", 1.0),
        "secondary": ("SOLUSDT.OTC", 1.0),
        "group": (("ETHUSDT.OTC", 1.0), ("SOLUSDT.OTC", 1.0), ("ADAUSDT.OTC", 1.0), ("XRPUSDT.OTC", 1.0)),
    },
    "ETHUSDT.OTC": {
        "primary": ("BTCUSDT.OTC", 1.0),
        "secondary": ("SOLUSDT.OTC", 1.0),
        "group": (("BTCUSDT.OTC", 1.0), ("SOLUSDT.OTC", 1.0), ("ADAUSDT.OTC", 1.0), ("XRPUSDT.OTC", 1.0)),
    },
    "SOLUSDT.OTC": {
        "primary": ("BTCUSDT.OTC", 1.0),
        "secondary": ("ETHUSDT.OTC", 1.0),
        "group": (("BTCUSDT.OTC", 1.0), ("ETHUSDT.OTC", 1.0), ("ADAUSDT.OTC", 1.0), ("XRPUSDT.OTC", 1.0)),
    },
    "ADAUSDT.OTC": {
        "primary": ("BTCUSDT.OTC", 1.0),
        "secondary": ("ETHUSDT.OTC", 1.0),
        "group": (("BTCUSDT.OTC", 1.0), ("ETHUSDT.OTC", 1.0), ("SOLUSDT.OTC", 1.0), ("XRPUSDT.OTC", 1.0)),
    },
    "XRPUSDT.OTC": {
        "primary": ("BTCUSDT.OTC", 1.0),
        "secondary": ("ETHUSDT.OTC", 1.0),
        "group": (("BTCUSDT.OTC", 1.0), ("ETHUSDT.OTC", 1.0), ("SOLUSDT.OTC", 1.0), ("ADAUSDT.OTC", 1.0)),
    },
    "EURUSD.OTC": {
        "primary": ("GBPUSD.OTC", 1.0),
        "secondary": ("USDJPY.OTC", -1.0),
        "group": (("GBPUSD.OTC", 1.0), ("USDJPY.OTC", -1.0), ("EURGBP.OTC", 1.0)),
    },
    "GBPUSD.OTC": {
        "primary": ("EURUSD.OTC", 1.0),
        "secondary": ("USDJPY.OTC", -1.0),
        "group": (("EURUSD.OTC", 1.0), ("USDJPY.OTC", -1.0), ("EURGBP.OTC", -1.0)),
    },
    "USDJPY.OTC": {
        "primary": ("EURUSD.OTC", -1.0),
        "secondary": ("GBPUSD.OTC", -1.0),
        "group": (("EURUSD.OTC", -1.0), ("GBPUSD.OTC", -1.0)),
    },
    "EURGBP.OTC": {
        "primary": ("EURUSD.OTC", 1.0),
        "secondary": ("GBPUSD.OTC", -1.0),
        "group": (("EURUSD.OTC", 1.0), ("GBPUSD.OTC", -1.0)),
    },
    "GOOGLUSDT.OTC": {
        "primary": ("BTCUSDT.OTC", 1.0),
        "secondary": ("EURUSD.OTC", 1.0),
        "group": (("BTCUSDT.OTC", 1.0), ("ETHUSDT.OTC", 1.0), ("EURUSD.OTC", 1.0)),
    },
}

CROSS_ASSET_NAMES: tuple[str, ...] = (
    "ca_rel_strength_1",
    "ca_rel_strength_5",
    "ca_peer2_rel_strength_1",
    "ca_divergence_score",
    "ca_rolling_corr_20",
    "ca_group_confirmation",
    "ca_group_mean_ret_1",
    "ca_shared_vol_ratio",
    "ca_peer_dispersion",
)


def _contiguous_log_returns(
    open_time_ms: np.ndarray,
    close: np.ndarray,
    bar_ms: int,
    step: int = 1,
) -> np.ndarray:
    """Calcula log-retorno estritamente contíguo em [t-step, t]; NaN se houver lacuna."""
    t = np.asarray(open_time_ms, dtype=np.int64)
    c = np.asarray(close, dtype=float)
    n = len(c)
    out = np.full(n, np.nan, dtype=float)
    if n <= step or step <= 0 or bar_ms <= 0:
        return out
    expected_dt = int(bar_ms) * int(step)
    dt = t[step:] - t[:-step]
    valid = (dt == expected_dt) & np.isfinite(c[step:]) & np.isfinite(c[:-step]) & (c[step:] > 0.0) & (c[:-step] > 0.0)
    if np.any(valid):
        idx = np.where(valid)[0] + step
        out[idx] = np.log(c[idx] / c[idx - step])
    return out


def _align_closed_peer_series(
    target_open_time_ms: np.ndarray,
    peer_open_time_ms: np.ndarray,
    peer_values: np.ndarray,
    bar_ms: int,
    peer_complete: np.ndarray | None = None,
    max_staleness_ms: int | None = None,
) -> np.ndarray:
    """Alinha série peer ao fechamento do candle target usando apenas candles peer já fechados."""
    t_target = np.asarray(target_open_time_ms, dtype=np.int64)
    t_peer = np.asarray(peer_open_time_ms, dtype=np.int64)
    v_peer = np.asarray(peer_values, dtype=float)
    n_target = len(t_target)
    aligned = np.full(n_target, np.nan, dtype=float)
    if n_target == 0 or len(t_peer) == 0:
        return aligned

    if peer_complete is not None:
        comp_mask = np.asarray(peer_complete, dtype=bool)
        if len(comp_mask) == len(t_peer):
            t_peer = t_peer[comp_mask]
            v_peer = v_peer[comp_mask]
    if len(t_peer) == 0:
        return aligned

    # Garante ordem temporal crescente no peer
    if len(t_peer) > 1 and np.any(t_peer[1:] < t_peer[:-1]):
        order = np.argsort(t_peer, kind="mergesort")
        t_peer = t_peer[order]
        v_peer = v_peer[order]

    target_close_ms = t_target + int(bar_ms)
    peer_close_ms = t_peer + int(bar_ms)
    staleness_limit = int(bar_ms) if max_staleness_ms is None else int(max_staleness_ms)

    # Índice do último candle peer com peer_close_ms <= target_close_ms
    idx = np.searchsorted(peer_close_ms, target_close_ms, side="right") - 1
    valid = idx >= 0
    if not np.any(valid):
        return aligned

    valid_pos = np.where(valid)[0]
    matched_idx = idx[valid_pos]
    age = target_close_ms[valid_pos] - peer_close_ms[matched_idx]
    fresh = (age >= 0) & (age <= staleness_limit)
    if np.any(fresh):
        aligned[valid_pos[fresh]] = v_peer[matched_idx[fresh]]
    return aligned


def _rolling_causal_corr(x: np.ndarray, y: np.ndarray, window: int = 20, min_obs: int = 8) -> np.ndarray:
    """Correlação de Pearson causal em janela [t-window+1, t], ignorando pares com NaN."""
    n = len(x)
    out = np.full(n, np.nan, dtype=float)
    if n < min_obs:
        return out
    finite = np.isfinite(x) & np.isfinite(y)
    # Soma acumulada vetorizada O(N)
    xf = np.where(finite, x, 0.0)
    yf = np.where(finite, y, 0.0)
    cnt = finite.astype(np.int64)

    cs_n = np.concatenate(([0], np.cumsum(cnt)))
    cs_x = np.concatenate(([0.0], np.cumsum(xf)))
    cs_y = np.concatenate(([0.0], np.cumsum(yf)))
    cs_xx = np.concatenate(([0.0], np.cumsum(xf * xf)))
    cs_yy = np.concatenate(([0.0], np.cumsum(yf * yf)))
    cs_xy = np.concatenate(([0.0], np.cumsum(xf * yf)))

    idx = np.arange(n)
    lo = np.maximum(0, idx - window + 1)
    hi = idx + 1

    w_n = (cs_n[hi] - cs_n[lo]).astype(float)
    s_x = cs_x[hi] - cs_x[lo]
    s_y = cs_y[hi] - cs_y[lo]
    s_xx = cs_xx[hi] - cs_xx[lo]
    s_yy = cs_yy[hi] - cs_yy[lo]
    s_xy = cs_xy[hi] - cs_xy[lo]

    ok = w_n >= float(min_obs)
    if np.any(ok):
        wn = w_n[ok]
        cov = s_xy[ok] - (s_x[ok] * s_y[ok]) / wn
        vx = np.maximum(0.0, s_xx[ok] - (s_x[ok] * s_x[ok]) / wn)
        vy = np.maximum(0.0, s_yy[ok] - (s_y[ok] * s_y[ok]) / wn)
        denom = np.sqrt(vx * vy)
        corr = np.where(denom > 1e-12, cov / np.maximum(denom, 1e-12), 0.0)
        out[ok] = np.clip(corr, -1.0, 1.0)
    return out


def _rolling_causal_std(x: np.ndarray, window: int, min_obs: int) -> np.ndarray:
    n = len(x)
    out = np.full(n, np.nan, dtype=float)
    if n < min_obs:
        return out
    finite = np.isfinite(x)
    xf = np.where(finite, x, 0.0)
    cnt = finite.astype(np.int64)
    cs_n = np.concatenate(([0], np.cumsum(cnt)))
    cs_x = np.concatenate(([0.0], np.cumsum(xf)))
    cs_xx = np.concatenate(([0.0], np.cumsum(xf * xf)))
    idx = np.arange(n)
    lo = np.maximum(0, idx - window + 1)
    hi = idx + 1
    w_n = (cs_n[hi] - cs_n[lo]).astype(float)
    ok = w_n >= float(min_obs)
    if np.any(ok):
        wn = w_n[ok]
        s_x = cs_x[hi[ok]] - cs_x[lo[ok]]
        s_xx = cs_xx[hi[ok]] - cs_xx[lo[ok]]
        var = np.maximum(0.0, (s_xx / wn) - (s_x / wn) ** 2)
        out[ok] = np.sqrt(var)
    return out


def cross_asset_matrix(
    target_symbol: str,
    target_open_time_ms: np.ndarray,
    target_close: np.ndarray,
    peer_series: Mapping[str, Mapping[str, np.ndarray]],
    *,
    bar_ms: int = 60_000,
    max_staleness_ms: int | None = None,
) -> np.ndarray:
    """Constrói matriz (N, 9) de features causais Cross-Asset para `target_symbol`.

    `peer_series` mapeia símbolo -> {"open_time_ms": ndarray, "close": ndarray, opcional "complete": bool ndarray}.
    """
    t_target = np.asarray(target_open_time_ms, dtype=np.int64)
    c_target = np.asarray(target_close, dtype=float)
    n = len(t_target)
    mat = np.full((n, len(CROSS_ASSET_NAMES)), np.nan, dtype=float)
    if n == 0:
        return mat

    rel = PEER_RELATIONS.get(target_symbol)
    if rel is None:
        # Fallback genérico: usa todos os peers disponíveis com sinal +1
        others = tuple((sym, 1.0) for sym in sorted(peer_series.keys()) if sym != target_symbol)
        if not others:
            return mat
        rel = {
            "primary": others[0],
            "secondary": others[1] if len(others) > 1 else others[0],
            "group": others,
        }

    ret1_target = _contiguous_log_returns(t_target, c_target, bar_ms, step=1)
    ret5_target = _contiguous_log_returns(t_target, c_target, bar_ms, step=5)
    vol20_target = _rolling_causal_std(ret1_target, window=20, min_obs=6)

    def _aligned_peer_rets(sym: str, sign: float) -> tuple[np.ndarray, np.ndarray]:
        pdata = peer_series.get(sym)
        if pdata is None:
            return np.full(n, np.nan, dtype=float), np.full(n, np.nan, dtype=float)
        pt = np.asarray(pdata["open_time_ms"], dtype=np.int64)
        pc = np.asarray(pdata["close"], dtype=float)
        pcomp = pdata.get("complete")
        r1 = _contiguous_log_returns(pt, pc, bar_ms, step=1) * float(sign)
        r5 = _contiguous_log_returns(pt, pc, bar_ms, step=5) * float(sign)
        a1 = _align_closed_peer_series(t_target, pt, r1, bar_ms, peer_complete=pcomp, max_staleness_ms=max_staleness_ms)
        a5 = _align_closed_peer_series(t_target, pt, r5, bar_ms, peer_complete=pcomp, max_staleness_ms=max_staleness_ms)
        return a1, a5

    p1_sym, p1_sign = rel["primary"]
    p2_sym, p2_sign = rel["secondary"]
    p1_r1, p1_r5 = _aligned_peer_rets(p1_sym, p1_sign)
    p2_r1, _ = _aligned_peer_rets(p2_sym, p2_sign)

    # 0. Força relativa 1 barra (target vs peer primário)
    mat[:, 0] = ret1_target - p1_r1
    # 1. Força relativa 5 barras (target vs peer primário)
    mat[:, 1] = ret5_target - p1_r5
    # 2. Força relativa 1 barra vs peer secundário
    mat[:, 2] = ret1_target - p2_r1

    # 3. Divergência causal normalizada pela volatilidade local
    both_ok = np.isfinite(ret1_target) & np.isfinite(p1_r1)
    if np.any(both_ok):
        disagree = (np.sign(ret1_target[both_ok]) != np.sign(p1_r1[both_ok])).astype(float)
        scale = np.where(np.isfinite(vol20_target[both_ok]) & (vol20_target[both_ok] > 1e-9), vol20_target[both_ok], 1e-4)
        div = disagree * np.abs(ret1_target[both_ok] - p1_r1[both_ok]) / scale
        mat[both_ok, 3] = np.clip(div, 0.0, 10.0)

    # 4. Correlação móvel causal 20 barras
    mat[:, 4] = _rolling_causal_corr(ret1_target, p1_r1, window=20, min_obs=8)

    # 5-8. Grupo de peers (confirmação direcional, retorno médio, razão de volatilidade compartilhada, dispersão)
    group_r1_list: list[np.ndarray] = []
    for g_sym, g_sign in rel["group"]:
        if g_sym in peer_series and g_sym != target_symbol:
            gr1, _ = _aligned_peer_rets(g_sym, g_sign)
            group_r1_list.append(gr1)

    if group_r1_list:
        g_stack = np.vstack(group_r1_list)  # (K, N)
        g_finite = np.isfinite(g_stack)
        g_count = np.sum(g_finite, axis=0)
        has_any = g_count > 0

        g_sum = np.sum(np.where(g_finite, g_stack, 0.0), axis=0)
        g_mean = np.full(n, np.nan, dtype=float)
        g_mean[has_any] = g_sum[has_any] / g_count[has_any]
        mat[:, 6] = g_mean

        # Confirmação direcional do grupo em [-1, 1]
        g_sign_sum = np.sum(np.where(g_finite, np.sign(g_stack), 0.0), axis=0)
        g_dir = np.full(n, np.nan, dtype=float)
        g_dir[has_any] = g_sign_sum[has_any] / g_count[has_any]
        conf_ok = has_any & np.isfinite(ret1_target)
        mat[conf_ok, 5] = g_dir[conf_ok] * np.sign(ret1_target[conf_ok])

        # Razão de volatilidade compartilhada (curta 5 vs média 20 sobre retorno médio do grupo)
        g_vol5 = _rolling_causal_std(g_mean, window=5, min_obs=3)
        g_vol20 = _rolling_causal_std(g_mean, window=20, min_obs=8)
        vr_ok = np.isfinite(g_vol5) & np.isfinite(g_vol20) & (g_vol20 > 1e-12)
        mat[vr_ok, 7] = np.clip(g_vol5[vr_ok] / g_vol20[vr_ok], 0.0, 5.0)

        # Dispersão cross-sectional do grupo
        has_disp = g_count >= 2
        if np.any(has_disp):
            diff_sq = np.where(g_finite, (g_stack - g_mean[None, :]) ** 2, 0.0)
            g_var = np.sum(diff_sq, axis=0) / np.maximum(g_count, 1)
            mat[has_disp, 8] = np.sqrt(np.maximum(0.0, g_var[has_disp]))

    return mat
