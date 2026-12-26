"""Ciclos 101-110 — Investigacao de Fronteira: Sinal Real vs. Limite Informacional.

Modulo estritamente offline/diagnostico e 100% causal para testar 3 frentes ineditas
sobre o baseline congelado do TITAN Vision AI sem alterar execucao ou travas:

1. Frente 1 (Ciclos 101-103): Estratificacao ex-ante por decis de volatilidade/instabilidade
   prevista (motor de volatilidade usado APENAS como estratificador, nunca como palpite direcional),
   com bootstrap em blocos (MBB), estabilidade inter-folds e correcao BH/FDR + Bonferroni.
2. Frente 2 (Ciclos 104-105): Acoplamento causal inter-ativos OTC (estritamente t - k, k >= 1,
   proibindo features contemporaneas k=0 e normalizacao cross-sectional futura), testando ganho
   em direcao e em regime/volatilidade contra o MINIMAL_FROZEN_BASELINE via Purged Walk-Forward.
3. Frente 3 (Ciclos 106-107): Modelo causal de 3 classes (UP / DOWN / NO_EDGE) e filtro de
   duracao/exaustao de regime por drift (BOCPD + HMM causal + RegimeDurationSurvival), comparando
   a curva EV80 x cobertura contra o baseline binario e bloqueando colapso de cobertura (< 1%).

TRAVAS INEGOCIAVEIS:
- FRONTIER_MODE = "OFFLINE_DIAGNOSTIC_ONLY"
- REAL_ORDERS = 0
- LIVE_EXECUTION = "DISABLED"
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from app.architecture_registry import (
    experimental_profile_label,
    extract_minimal_causal_features,
)
from app.cross_asset_latency import CrossAssetCausalCoupler
from app.regime_intelligence import (
    BayesianOnlineChangePointDetector,
    RegimeDurationSurvival,
    SimplifiedCausalHMM,
)
from app.volatility_engine import (
    VolatilityForecastModel,
    build_causal_volatility_features,
    build_volatility_targets,
    evaluate_volatility_predictions,
)

FRONTIER_MODE: str = "OFFLINE_DIAGNOSTIC_ONLY"
REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
DEFAULT_PAYOUT: float = 0.80
BREAKEVEN_WIN_RATE_80: float = 1.0 / (1.0 + DEFAULT_PAYOUT)
MIN_OPERATIONAL_COVERAGE: float = 0.01
MIN_OPERATIONAL_SAMPLES: int = 30


def _exact_binomial_upper_tail(k: int, n: int, p0: float) -> float:
    """Exact one-sided binomial upper-tail p-value P(X >= k) for X ~ Binom(n, p0)."""
    if n <= 0:
        return 1.0
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    p = min(max(float(p0), 1e-12), 1.0 - 1e-12)
    # Use exact sum for n <= 2000; normal continuity-corrected bound for large n
    if n > 2000:
        mean = n * p
        sd = math.sqrt(n * p * (1.0 - p))
        z = (k - 0.5 - mean) / max(sd, 1e-12)
        return float(min(1.0, max(1e-12, _normal_sf(z))))
    log_p = math.log(p)
    log_q = math.log(1.0 - p)
    lg_n1 = math.lgamma(n + 1)
    total = 0.0
    for i in range(k, n + 1):
        log_pmf = lg_n1 - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * log_p + (n - i) * log_q
        total += math.exp(log_pmf)
    return float(min(1.0, max(1e-12, total)))


def _normal_sf(z: float) -> float:
    """Survival function P(Z > z) for standard normal using math.erfc."""
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def compute_brier_skill_score(y_true: np.ndarray, probs: np.ndarray) -> float:
    """Computes Brier Skill Score against empirical base-rate climatology."""
    yv = np.asarray(y_true, dtype=float)
    pv = np.clip(np.asarray(probs, dtype=float), 0.0, 1.0)
    mask = np.isfinite(yv) & np.isfinite(pv) & ((yv == 0.0) | (yv == 1.0))
    if not np.any(mask):
        return 0.0
    yv = yv[mask]
    pv = pv[mask]
    base = float(np.mean(yv))
    brier = float(np.mean((pv - yv) ** 2))
    clim = base * (1.0 - base)
    if clim <= 1e-12:
        return 0.0
    return float(1.0 - brier / clim)


def moving_block_bootstrap_ev_lcb(
    hits: np.ndarray,
    *,
    payout: float = DEFAULT_PAYOUT,
    block_size: int = 20,
    n_boot: int = 400,
    alpha: float = 0.05,
    seed: int = 101,
) -> dict[str, Any]:
    """Deterministic Moving Block Bootstrap for directional WR, EV and one-sided p-value (H1: EV > 0)."""
    h = np.asarray(hits, dtype=float)
    h = h[np.isfinite(h)]
    n = int(len(h))
    if n == 0:
        return {
            "n": 0,
            "win_rate": None,
            "ev": None,
            "ev_lcb": None,
            "ev_ucb": None,
            "se_ev": None,
            "p_value": 1.0,
        }

    ev_series = np.where(h > 0.5, float(payout), -1.0)
    wr = float(np.mean(h > 0.5))
    ev_mean = float(np.mean(ev_series))

    if n < 5:
        return {
            "n": n,
            "win_rate": round(wr, 6),
            "ev": round(ev_mean, 6),
            "ev_lcb": round(ev_mean - 1.0, 6),
            "ev_ucb": round(ev_mean + 1.0, 6),
            "se_ev": None,
            "p_value": 1.0,
        }

    blk = max(1, min(int(block_size), max(1, n // 3)))
    n_blocks = int(math.ceil(n / blk))
    max_start = max(1, n - blk + 1)
    rng = np.random.default_rng(int(seed))

    starts = rng.integers(0, max_start, size=(int(n_boot), n_blocks))
    offsets = np.arange(blk, dtype=np.int64)[None, None, :]
    idx = (starts[:, :, None] + offsets).reshape(int(n_boot), n_blocks * blk)[:, :n]
    boot_means = ev_series[idx].mean(axis=1)

    ev_lcb = float(np.quantile(boot_means, alpha))
    ev_ucb = float(np.quantile(boot_means, 1.0 - alpha))
    se_ev = float(np.std(boot_means, ddof=1))

    if se_ev <= 1e-12:
        p_mbb = 1.0 if ev_mean <= 0.0 else 1e-12
    else:
        z = ev_mean / se_ev
        p_mbb = float(min(1.0, max(1e-12, _normal_sf(z))))
    k_wins = int(np.sum(h > 0.5))
    p_breakeven = 1.0 / (1.0 + float(payout))
    p_binom = _exact_binomial_upper_tail(k_wins, n, p_breakeven)
    p_val = float(max(p_mbb, p_binom))

    return {
        "n": n,
        "win_rate": round(wr, 6),
        "ev": round(ev_mean, 6),
        "ev_lcb": round(ev_lcb, 6),
        "ev_ucb": round(ev_ucb, 6),
        "se_ev": round(se_ev, 6),
        "p_value": round(p_val, 8),
    }


def apply_multiple_testing_corrections(
    p_values: Sequence[float],
    *,
    alpha: float = 0.05,
) -> list[dict[str, Any]]:
    """Applies Benjamini-Hochberg (BH/FDR) and Bonferroni corrections."""
    m = len(p_values)
    if m == 0:
        return []
    p_arr = np.clip(np.asarray(p_values, dtype=float), 0.0, 1.0)
    order = np.argsort(p_arr, kind="mergesort")
    ranked = p_arr[order]
    q_ranked = np.empty(m, dtype=float)
    running_min = 1.0
    for i in range(m - 1, -1, -1):
        rank = i + 1
        val = min(1.0, float(ranked[i]) * m / rank)
        running_min = min(running_min, val)
        q_ranked[i] = running_min

    q_bh = np.empty(m, dtype=float)
    q_bh[order] = q_ranked
    p_bonf = np.minimum(1.0, p_arr * m)

    out: list[dict[str, Any]] = []
    for i in range(m):
        out.append(
            {
                "p_raw": round(float(p_arr[i]), 8),
                "q_bh": round(float(q_bh[i]), 8),
                "p_bonferroni": round(float(p_bonf[i]), 8),
                "bh_significant": bool(q_bh[i] < alpha),
                "bonferroni_significant": bool(p_bonf[i] < alpha),
            }
        )
    return out


# =====================================================================
# FRENTE 1 (CICLOS 101-103) — ESTRATIFICACAO EX-ANTE POR DECIS DE VOLATILIDADE
# =====================================================================


def compute_train_only_decile_edges(
    train_scores: np.ndarray,
    *,
    n_deciles: int = 10,
) -> np.ndarray:
    """Computes decile bin edges strictly on train-fold scores (no lookahead)."""
    if n_deciles < 2:
        raise ValueError("n_deciles must be >= 2.")
    s = np.asarray(train_scores, dtype=float)
    s = s[np.isfinite(s)]
    if len(s) == 0:
        edges = np.linspace(0.0, 1.0, n_deciles + 1)
    else:
        qs = np.linspace(0.0, 1.0, n_deciles + 1)
        edges = np.quantile(s, qs)
    edges = np.asarray(edges, dtype=float)
    edges[0] = -np.inf
    edges[-1] = np.inf
    return edges


def assign_ex_ante_deciles(test_scores: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """Maps out-of-sample scores to 1..n_deciles using pre-fitted train-only edges."""
    s = np.asarray(test_scores, dtype=float)
    n_deciles = len(edges) - 1
    inner = edges[1:-1]
    bins = np.searchsorted(inner, s, side="right") + 1
    return np.clip(bins, 1, n_deciles).astype(int)


def evaluate_volatility_decile_stratification(
    o: np.ndarray,
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
    *,
    target_vol: str = "expansion",
    payout: float = DEFAULT_PAYOUT,
    n_folds: int = 4,
    purge: int = 30,
    embargo: int = 30,
    n_deciles: int = 10,
    min_coverage: float = MIN_OPERATIONAL_COVERAGE,
    vol_horizon: int = 5,
    block_size: int = 20,
    n_boot: int = 300,
    seed: int = 101,
) -> dict[str, Any]:
    """Stratifies OOS directional trades into ex-ante deciles (Q1-Q10) of predicted volatility.

    The volatility engine is used EXCLUSIVELY as an ex-ante stratifier (fit on train fold only),
    never as a directional bet. Directional probabilities come strictly from the minimal causal
    baseline fit on the same train fold.
    """
    o = np.asarray(o, dtype=float)
    h = np.asarray(h, dtype=float)
    l = np.asarray(l, dtype=float)
    c = np.asarray(c, dtype=float)
    n = len(c)
    if n < 200:
        raise ValueError(f"Series too short for purged walk-forward stratification: {n}")

    X_vol, _ = build_causal_volatility_features(o, h, l, c)
    y_vol_map = build_volatility_targets(h, l, c, horizon=vol_horizon)
    if target_vol not in y_vol_map:
        raise ValueError(f"Unknown target_vol={target_vol!r}")
    y_vol = y_vol_map[target_vol]

    X_dir = extract_minimal_causal_features(o, h, l, c)
    y_dir = np.full(n, -1, dtype=int)
    y_dir[:-1] = (c[1:] > c[:-1]).astype(int)

    fold_size = n // (n_folds + 1)
    oos_deciles: list[np.ndarray] = []
    oos_hits: list[np.ndarray] = []
    oos_folds: list[np.ndarray] = []
    oos_vol_true: list[np.ndarray] = []
    oos_vol_prob: list[np.ndarray] = []
    oos_dir_true: list[np.ndarray] = []
    oos_dir_prob: list[np.ndarray] = []

    for f in range(n_folds):
        train_end = fold_size * (f + 1) - purge
        test_start = fold_size * (f + 1) + embargo
        test_end = min(n - 1, fold_size * (f + 2))
        if train_end < 80 or test_start >= test_end:
            continue

        vol_train_end = max(60, train_end - vol_horizon)
        vol_model = VolatilityForecastModel(target_name=target_vol, l2_alpha=10.0)
        vol_model.fit(X_vol[30:vol_train_end], y_vol[30:vol_train_end])
        train_vol_scores = vol_model.predict_proba(X_vol[30:vol_train_end])
        edges = compute_train_only_decile_edges(train_vol_scores, n_deciles=n_deciles)

        test_vol_scores = vol_model.predict_proba(X_vol[test_start:test_end])
        test_dec = assign_ex_ante_deciles(test_vol_scores, edges)

        y_tr = y_dir[30:train_end]
        X_tr = X_dir[30:train_end]
        valid_tr = (y_tr == 0) | (y_tr == 1)
        if int(np.sum(valid_tr)) < 40 or len(np.unique(y_tr[valid_tr])) < 2:
            continue

        sc = StandardScaler()
        X_tr_s = sc.fit_transform(X_tr[valid_tr])
        clf = LogisticRegression(C=0.1, max_iter=300)
        clf.fit(X_tr_s, y_tr[valid_tr])

        X_te_s = sc.transform(X_dir[test_start:test_end])
        p_up = clf.predict_proba(X_te_s)[:, 1]
        y_te = y_dir[test_start:test_end]
        valid_te = (y_te == 0) | (y_te == 1)
        if not np.any(valid_te):
            continue

        pred_dir = (p_up[valid_te] >= 0.5).astype(int)
        hits = (pred_dir == y_te[valid_te]).astype(int)

        oos_deciles.append(test_dec[valid_te])
        oos_hits.append(hits)
        oos_folds.append(np.full(len(hits), f, dtype=int))
        oos_vol_true.append(y_vol[test_start:test_end][valid_te])
        oos_vol_prob.append(test_vol_scores[valid_te])
        oos_dir_true.append(y_te[valid_te])
        oos_dir_prob.append(p_up[valid_te])

    if not oos_hits:
        return {
            "mode": FRONTIER_MODE,
            "real_orders": REAL_ORDERS,
            "live_execution": LIVE_EXECUTION,
            "target_vol": target_vol,
            "n_total": 0,
            "vol_eval": {},
            "deciles": [],
        }

    all_dec = np.concatenate(oos_deciles)
    all_hits = np.concatenate(oos_hits)
    all_folds = np.concatenate(oos_folds)
    all_vol_y = np.concatenate(oos_vol_true)
    all_vol_p = np.concatenate(oos_vol_prob)
    all_dir_y = np.concatenate(oos_dir_true)
    all_dir_p = np.concatenate(oos_dir_prob)

    n_total = int(len(all_hits))
    vol_eval = evaluate_volatility_predictions(all_vol_y, all_vol_p)
    overall_boot = moving_block_bootstrap_ev_lcb(
        all_hits,
        payout=payout,
        block_size=block_size,
        n_boot=n_boot,
        seed=seed,
    )
    overall_auc = float(roc_auc_score(all_dir_y, all_dir_p)) if len(np.unique(all_dir_y)) >= 2 else 0.5

    decile_rows: list[dict[str, Any]] = []
    for q in range(1, n_deciles + 1):
        mask = all_dec == q
        h_q = all_hits[mask]
        f_q = all_folds[mask]
        cov = float(len(h_q) / n_total) if n_total > 0 else 0.0
        boot = moving_block_bootstrap_ev_lcb(
            h_q,
            payout=payout,
            block_size=block_size,
            n_boot=n_boot,
            seed=seed + q,
        )
        fold_evs: list[float] = []
        for f_id in sorted(set(int(x) for x in all_folds)):
            fm = f_q == f_id
            if int(np.sum(fm)) >= 5:
                wr_f = float(np.mean(h_q[fm]))
                fold_evs.append(wr_f * payout - (1.0 - wr_f))
        fold_std = float(np.std(fold_evs, ddof=1)) if len(fold_evs) >= 2 else None
        folds_pos = int(sum(1 for e in fold_evs if e > 0.0))

        decile_rows.append(
            {
                "decile": f"Q{q}",
                "decile_index": q,
                "n": int(len(h_q)),
                "coverage": round(cov, 6),
                "win_rate": boot["win_rate"],
                "ev80": boot["ev"],
                "ev_lcb": boot["ev_lcb"],
                "p_value": boot["p_value"],
                "folds_evaluated": len(fold_evs),
                "folds_positive_ev": folds_pos,
                "inter_fold_ev_std": round(fold_std, 6) if fold_std is not None else None,
                "meets_coverage_guard": bool(cov >= min_coverage),
            }
        )

    return {
        "mode": FRONTIER_MODE,
        "real_orders": REAL_ORDERS,
        "live_execution": LIVE_EXECUTION,
        "experimental_profile": experimental_profile_label(False),
        "target_vol": target_vol,
        "n_total": n_total,
        "overall_dir_auc": round(overall_auc, 6),
        "overall_win_rate": overall_boot["win_rate"],
        "overall_ev80": overall_boot["ev"],
        "overall_ev_lcb": overall_boot["ev_lcb"],
        "vol_eval": vol_eval,
        "deciles": decile_rows,
    }


def aggregate_decile_hypotheses(
    records: Sequence[Mapping[str, Any]],
    *,
    alpha: float = 0.05,
    min_coverage: float = MIN_OPERATIONAL_COVERAGE,
) -> dict[str, Any]:
    """Applies BH/FDR + Bonferroni across all (TF x asset x decile) hypotheses and checks discovery criteria."""
    if not records:
        return {
            "n_hypotheses": 0,
            "bh_survivors": 0,
            "bonferroni_survivors": 0,
            "real_discoveries": 0,
            "best_candidate": None,
            "verdict": "AGUARDAR",
            "records": [],
        }

    p_vals = [float(r.get("p_value", 1.0)) for r in records]
    corr = apply_multiple_testing_corrections(p_vals, alpha=alpha)

    enriched: list[dict[str, Any]] = []
    bh_surv = 0
    bonf_surv = 0
    real_disc = 0

    for r, c_info in zip(records, corr):
        row = dict(r)
        row.update(c_info)
        ev = row.get("ev80")
        lcb = row.get("ev_lcb")
        cov = float(row.get("coverage") or 0.0)
        is_bh = bool(c_info["bh_significant"])
        is_bonf = bool(c_info["bonferroni_significant"])
        if is_bh:
            bh_surv += 1
        if is_bonf:
            bonf_surv += 1
        is_real = (
            ev is not None
            and lcb is not None
            and float(ev) > 0.0
            and float(lcb) > 0.0
            and cov >= min_coverage
            and is_bh
        )
        row["real_discovery"] = bool(is_real)
        if is_real:
            real_disc += 1
        enriched.append(row)

    valid_with_ev = [r for r in enriched if r.get("ev80") is not None and float(r.get("coverage") or 0.0) >= min_coverage]
    best = max(valid_with_ev, key=lambda x: float(x["ev80"])) if valid_with_ev else None

    return {
        "n_hypotheses": len(enriched),
        "bh_survivors": bh_surv,
        "bonferroni_survivors": bonf_surv,
        "real_discoveries": real_disc,
        "best_candidate": best,
        "verdict": "CANDIDATE_OFFLINE_REVIEW" if real_disc > 0 else "AGUARDAR",
        "records": enriched,
    }


# =====================================================================
# FRENTE 2 (CICLOS 104-105) — ACOPLAMENTO CAUSAL INTER-ATIVOS OTC
# =====================================================================


def build_strictly_causal_cross_asset_features(
    *,
    target_symbol: str,
    timestamps_ms: np.ndarray,
    close_by_symbol: Mapping[str, np.ndarray],
    high_by_symbol: Mapping[str, np.ndarray] | None = None,
    low_by_symbol: Mapping[str, np.ndarray] | None = None,
    lag_k: int = 1,
    vol_window: int = 10,
    interval_ms: int = 60_000,
) -> dict[str, Any]:
    """Builds strictly lagged (t - k, k >= 1) peer return + volatility features.

    Prohibits contemporaneous t features (lag_k < 1 raises ValueError) and any
    cross-sectional future normalization.
    """
    if isinstance(lag_k, bool) or not isinstance(lag_k, int) or lag_k < 1:
        raise ValueError("Contemporaneous k=0 cross-asset coupling is strictly prohibited; use lag_k >= 1.")
    if vol_window < 2:
        raise ValueError("vol_window must be >= 2.")

    ts = np.asarray(timestamps_ms, dtype=np.int64)
    n = len(ts)
    peers = sorted(s for s in close_by_symbol.keys() if s != target_symbol)

    coupler = CrossAssetCausalCoupler(lag_k=lag_k)
    base_res = coupler.build_lagged_features(
        target_symbol=target_symbol,
        timestamps_ms=ts,
        close_by_symbol=close_by_symbol,
        interval_ms=interval_ms,
    )
    ret_feats = np.asarray(base_res["features"], dtype=float)
    ret_names = list(base_res["feature_names"])

    vol_names = [
        f"peer_mean_rv{vol_window}_k{lag_k}",
        f"peer_disp_rv{vol_window}_k{lag_k}",
        f"peer_max_rv{vol_window}_k{lag_k}",
        f"peer_mean_range{vol_window}_k{lag_k}",
    ]
    if n == 0 or not peers:
        vol_feats = np.zeros((n, 4), dtype=float)
        return {
            "features": np.hstack([ret_feats, vol_feats]) if n > 0 else np.zeros((0, 8), dtype=float),
            "feature_names": ret_names + vol_names,
            "lag_k": lag_k,
            "vol_window": vol_window,
            "n_peers": len(peers),
            "aligned_timestamps": bool(base_res["aligned_timestamps"]),
        }

    peer_rv = np.full((n, len(peers)), np.nan, dtype=float)
    peer_rng = np.full((n, len(peers)), np.nan, dtype=float)

    for p_idx, sym in enumerate(peers):
        c = np.asarray(close_by_symbol[sym], dtype=float)
        if len(c) != n:
            raise ValueError(f"Unaligned peer close series for {sym}: {len(c)} != {n}")
        safe_c = np.maximum(c, 1e-12)
        log_ret = np.zeros(n, dtype=float)
        log_ret[1:] = np.diff(np.log(safe_c))

        cs1 = np.cumsum(np.insert(log_ret, 0, 0.0))
        cs2 = np.cumsum(np.insert(log_ret * log_ret, 0, 0.0))
        idx = np.arange(n)
        lo = np.maximum(0, idx - vol_window + 1)
        cnt = np.maximum(idx - lo + 1, 1)
        m1 = (cs1[idx + 1] - cs1[lo]) / cnt
        m2 = (cs2[idx + 1] - cs2[lo]) / cnt
        rv_u = np.sqrt(np.maximum(m2 - m1 * m1, 0.0))

        if high_by_symbol is not None and low_by_symbol is not None and sym in high_by_symbol and sym in low_by_symbol:
            hi = np.asarray(high_by_symbol[sym], dtype=float)
            lo_p = np.asarray(low_by_symbol[sym], dtype=float)
            rel_rng = np.maximum(hi - lo_p, 0.0) / safe_c
        else:
            rel_rng = np.abs(log_ret)
        cs_r = np.cumsum(np.insert(rel_rng, 0, 0.0))
        rng_u = (cs_r[idx + 1] - cs_r[lo]) / cnt

        if n > lag_k:
            valid_gap = (ts[lag_k:] - ts[:-lag_k]) >= lag_k * interval_ms
            peer_rv[lag_k:, p_idx] = np.where(valid_gap, rv_u[:-lag_k], np.nan)
            peer_rng[lag_k:, p_idx] = np.where(valid_gap, rng_u[:-lag_k], np.nan)

    vol_feats = np.zeros((n, 4), dtype=float)
    for t in range(n):
        row_rv = peer_rv[t]
        vr = row_rv[np.isfinite(row_rv)]
        if len(vr) > 0:
            vol_feats[t, 0] = float(np.mean(vr))
            vol_feats[t, 1] = float(np.std(vr))
            vol_feats[t, 2] = float(np.max(vr))
        row_rg = peer_rng[t]
        vg = row_rg[np.isfinite(row_rg)]
        if len(vg) > 0:
            vol_feats[t, 3] = float(np.mean(vg))

    return {
        "features": np.hstack([ret_feats, vol_feats]),
        "feature_names": ret_names + vol_names,
        "lag_k": lag_k,
        "vol_window": vol_window,
        "n_peers": len(peers),
        "aligned_timestamps": bool(base_res["aligned_timestamps"]),
    }


def verify_cross_asset_anti_leakage(
    *,
    target_symbol: str,
    timestamps_ms: np.ndarray,
    close_by_symbol: Mapping[str, np.ndarray],
    high_by_symbol: Mapping[str, np.ndarray] | None = None,
    low_by_symbol: Mapping[str, np.ndarray] | None = None,
    lag_k: int = 1,
    interval_ms: int = 60_000,
    perturb_tail: int = 100,
    perturb_factor: float = 1.25,
) -> dict[str, Any]:
    """Perturbs the last perturb_tail bars by +25% across all assets and verifies max_diff == 0.0 before cutoff."""
    n = len(timestamps_ms)
    cut = max(1, n - int(perturb_tail))
    base = build_strictly_causal_cross_asset_features(
        target_symbol=target_symbol,
        timestamps_ms=timestamps_ms,
        close_by_symbol=close_by_symbol,
        high_by_symbol=high_by_symbol,
        low_by_symbol=low_by_symbol,
        lag_k=lag_k,
        interval_ms=interval_ms,
    )["features"]

    p_close = {}
    for sym, arr in close_by_symbol.items():
        a = np.asarray(arr, dtype=float).copy()
        a[cut:] *= float(perturb_factor)
        p_close[sym] = a

    p_high = None
    if high_by_symbol is not None:
        p_high = {}
        for sym, arr in high_by_symbol.items():
            a = np.asarray(arr, dtype=float).copy()
            a[cut:] *= float(perturb_factor)
            p_high[sym] = a

    p_low = None
    if low_by_symbol is not None:
        p_low = {}
        for sym, arr in low_by_symbol.items():
            a = np.asarray(arr, dtype=float).copy()
            a[cut:] *= float(perturb_factor)
            p_low[sym] = a

    pert = build_strictly_causal_cross_asset_features(
        target_symbol=target_symbol,
        timestamps_ms=timestamps_ms,
        close_by_symbol=p_close,
        high_by_symbol=p_high,
        low_by_symbol=p_low,
        lag_k=lag_k,
        interval_ms=interval_ms,
    )["features"]

    max_diff = float(np.max(np.abs(base[:cut] - pert[:cut]))) if cut > 0 else 0.0
    return {
        "max_diff": max_diff,
        "anti_leakage_passed": bool(max_diff == 0.0),
        "cutoff_index": cut,
        "perturb_tail": int(perturb_tail),
        "perturb_factor": float(perturb_factor),
        "lag_k": int(lag_k),
    }


def evaluate_cross_asset_coupling_wf(
    *,
    target_symbol: str,
    timestamps_ms: np.ndarray,
    o: np.ndarray,
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
    close_by_symbol: Mapping[str, np.ndarray],
    high_by_symbol: Mapping[str, np.ndarray] | None = None,
    low_by_symbol: Mapping[str, np.ndarray] | None = None,
    lag_k: int = 1,
    interval_ms: int = 60_000,
    payout: float = DEFAULT_PAYOUT,
    n_folds: int = 4,
    purge: int = 30,
    embargo: int = 30,
    vol_horizon: int = 5,
    block_size: int = 20,
    n_boot: int = 300,
    seed: int = 104,
) -> dict[str, Any]:
    """Compares MINIMAL_FROZEN_BASELINE vs MINIMAL + strictly lagged cross-asset features via Purged WF.

    Evaluates BOTH directional prediction (AUC, BSS, EV80, LCB) and volatility/regime prediction (AUC, BSS).
    """
    o = np.asarray(o, dtype=float)
    h = np.asarray(h, dtype=float)
    l = np.asarray(l, dtype=float)
    c = np.asarray(c, dtype=float)
    n = len(c)

    X_base = extract_minimal_causal_features(o, h, l, c)
    X_vol_base, _ = build_causal_volatility_features(o, h, l, c)
    y_vol = build_volatility_targets(h, l, c, horizon=vol_horizon)["expansion"]

    cross_out = build_strictly_causal_cross_asset_features(
        target_symbol=target_symbol,
        timestamps_ms=timestamps_ms,
        close_by_symbol=close_by_symbol,
        high_by_symbol=high_by_symbol,
        low_by_symbol=low_by_symbol,
        lag_k=lag_k,
        interval_ms=interval_ms,
    )
    X_cross = np.asarray(cross_out["features"], dtype=float)
    X_dir_coupled = np.hstack([X_base, X_cross])
    X_vol_coupled = np.hstack([X_vol_base, X_cross])

    y_dir = np.full(n, -1, dtype=int)
    y_dir[:-1] = (c[1:] > c[:-1]).astype(int)

    fold_size = n // (n_folds + 1)
    start_offset = max(30, lag_k + 12)

    base_dir_p, coup_dir_p, dir_y_list = [], [], []
    base_vol_p, coup_vol_p, vol_y_list = [], [], []

    for f in range(n_folds):
        train_end = fold_size * (f + 1) - purge
        test_start = fold_size * (f + 1) + embargo + lag_k
        test_end = min(n - 1, fold_size * (f + 2))
        if train_end <= start_offset + 50 or test_start >= test_end:
            continue

        y_tr = y_dir[start_offset:train_end]
        valid_tr = (y_tr == 0) | (y_tr == 1)
        y_te = y_dir[test_start:test_end]
        valid_te = (y_te == 0) | (y_te == 1)
        if int(np.sum(valid_tr)) >= 40 and len(np.unique(y_tr[valid_tr])) >= 2 and np.any(valid_te):
            sc_b = StandardScaler()
            clf_b = LogisticRegression(C=0.1, max_iter=300)
            clf_b.fit(sc_b.fit_transform(X_base[start_offset:train_end][valid_tr]), y_tr[valid_tr])
            pb = clf_b.predict_proba(sc_b.transform(X_base[test_start:test_end][valid_te]))[:, 1]

            sc_c = StandardScaler()
            clf_c = LogisticRegression(C=0.1, max_iter=300)
            clf_c.fit(sc_c.fit_transform(X_dir_coupled[start_offset:train_end][valid_tr]), y_tr[valid_tr])
            pc = clf_c.predict_proba(sc_c.transform(X_dir_coupled[test_start:test_end][valid_te]))[:, 1]

            base_dir_p.append(pb)
            coup_dir_p.append(pc)
            dir_y_list.append(y_te[valid_te])

        v_train_end = max(start_offset + 40, train_end - vol_horizon)
        yv_tr = y_vol[start_offset:v_train_end]
        valid_vtr = (yv_tr == 0) | (yv_tr == 1)
        yv_te = y_vol[test_start:test_end]
        valid_vte = (yv_te == 0) | (yv_te == 1)
        if int(np.sum(valid_vtr)) >= 40 and len(np.unique(yv_tr[valid_vtr])) >= 2 and np.any(valid_vte):
            sc_vb = StandardScaler()
            clf_vb = LogisticRegression(C=0.1, max_iter=300)
            clf_vb.fit(sc_vb.fit_transform(X_vol_base[start_offset:v_train_end][valid_vtr]), yv_tr[valid_vtr])
            pvb = clf_vb.predict_proba(sc_vb.transform(X_vol_base[test_start:test_end][valid_vte]))[:, 1]

            sc_vc = StandardScaler()
            clf_vc = LogisticRegression(C=0.1, max_iter=300)
            clf_vc.fit(sc_vc.fit_transform(X_vol_coupled[start_offset:v_train_end][valid_vtr]), yv_tr[valid_vtr])
            pvc = clf_vc.predict_proba(sc_vc.transform(X_vol_coupled[test_start:test_end][valid_vte]))[:, 1]

            base_vol_p.append(pvb)
            coup_vol_p.append(pvc)
            vol_y_list.append(yv_te[valid_vte])

    if not dir_y_list:
        return {
            "mode": FRONTIER_MODE,
            "real_orders": REAL_ORDERS,
            "live_execution": LIVE_EXECUTION,
            "target_symbol": target_symbol,
            "lag_k": lag_k,
            "n_dir": 0,
            "verdict": "AGUARDAR",
        }

    yd = np.concatenate(dir_y_list)
    pbd = np.concatenate(base_dir_p)
    pcd = np.concatenate(coup_dir_p)

    base_auc = float(roc_auc_score(yd, pbd)) if len(np.unique(yd)) >= 2 else 0.5
    coup_auc = float(roc_auc_score(yd, pcd)) if len(np.unique(yd)) >= 2 else 0.5
    base_bss = compute_brier_skill_score(yd, pbd)
    coup_bss = compute_brier_skill_score(yd, pcd)

    base_hits = ((pbd >= 0.5).astype(int) == yd).astype(int)
    coup_hits = ((pcd >= 0.5).astype(int) == yd).astype(int)
    base_boot = moving_block_bootstrap_ev_lcb(base_hits, payout=payout, block_size=block_size, n_boot=n_boot, seed=seed)
    coup_boot = moving_block_bootstrap_ev_lcb(coup_hits, payout=payout, block_size=block_size, n_boot=n_boot, seed=seed + 1)

    vol_metrics: dict[str, Any] = {
        "n_vol": 0,
        "baseline_vol_auc": None,
        "coupled_vol_auc": None,
        "delta_vol_auc": None,
        "baseline_vol_bss": None,
        "coupled_vol_bss": None,
        "delta_vol_bss": None,
    }
    if vol_y_list:
        yv = np.concatenate(vol_y_list)
        pvb = np.concatenate(base_vol_p)
        pvc = np.concatenate(coup_vol_p)
        bv_auc = float(roc_auc_score(yv, pvb)) if len(np.unique(yv)) >= 2 else 0.5
        cv_auc = float(roc_auc_score(yv, pvc)) if len(np.unique(yv)) >= 2 else 0.5
        bv_bss = compute_brier_skill_score(yv, pvb)
        cv_bss = compute_brier_skill_score(yv, pvc)
        vol_metrics = {
            "n_vol": int(len(yv)),
            "baseline_vol_auc": round(bv_auc, 6),
            "coupled_vol_auc": round(cv_auc, 6),
            "delta_vol_auc": round(cv_auc - bv_auc, 6),
            "baseline_vol_bss": round(bv_bss, 6),
            "coupled_vol_bss": round(cv_bss, 6),
            "delta_vol_bss": round(cv_bss - bv_bss, 6),
        }

    delta_ev = (
        round(float(coup_boot["ev"]) - float(base_boot["ev"]), 6)
        if coup_boot["ev"] is not None and base_boot["ev"] is not None
        else None
    )
    has_edge = bool(
        coup_boot["ev"] is not None
        and coup_boot["ev_lcb"] is not None
        and coup_boot["ev"] > 0.0
        and coup_boot["ev_lcb"] > 0.0
    )

    return {
        "mode": FRONTIER_MODE,
        "real_orders": REAL_ORDERS,
        "live_execution": LIVE_EXECUTION,
        "experimental_profile": experimental_profile_label(False),
        "target_symbol": target_symbol,
        "lag_k": int(lag_k),
        "n_peers": int(cross_out["n_peers"]),
        "n_dir": int(len(yd)),
        "baseline_auc": round(base_auc, 6),
        "coupled_auc": round(coup_auc, 6),
        "delta_auc": round(coup_auc - base_auc, 6),
        "baseline_bss": round(base_bss, 6),
        "coupled_bss": round(coup_bss, 6),
        "delta_bss": round(coup_bss - base_bss, 6),
        "baseline_win_rate": base_boot["win_rate"],
        "coupled_win_rate": coup_boot["win_rate"],
        "baseline_ev80": base_boot["ev"],
        "coupled_ev80": coup_boot["ev"],
        "delta_ev80": delta_ev,
        "coupled_ev_lcb": coup_boot["ev_lcb"],
        "coupled_p_value": coup_boot["p_value"],
        "volatility_coupling": vol_metrics,
        "verdict": "CANDIDATE_OFFLINE_REVIEW" if has_edge else "AGUARDAR",
    }


# =====================================================================
# FRENTE 3 (CICLOS 106-107) — 3 CLASSES (UP/DOWN/NO_EDGE) & DRIFT NO-TRADE
# =====================================================================


@dataclass
class ThreeClassNoEdgeModel:
    """Causal 3-class classifier (0=DOWN, 1=NO_EDGE, 2=UP).

    NO_EDGE threshold is fitted strictly on train-fold |next_return| quantiles.
    """

    no_edge_quantile: float = 0.30
    l2_c: float = 0.1
    _scaler: StandardScaler | None = None
    _clf: LogisticRegression | None = None
    _abs_ret_threshold: float = 0.0
    _class_priors: tuple[float, float, float] = (0.35, 0.30, 0.35)

    def fit(self, X_train: np.ndarray, next_returns_train: np.ndarray) -> "ThreeClassNoEdgeModel":
        X = np.asarray(X_train, dtype=float)
        r = np.asarray(next_returns_train, dtype=float)
        valid = np.isfinite(r) & np.all(np.isfinite(X), axis=1)
        Xv = X[valid]
        rv = r[valid]
        if len(rv) < 60:
            self._scaler = None
            self._clf = None
            return self

        thr = float(np.quantile(np.abs(rv), self.no_edge_quantile))
        self._abs_ret_threshold = thr
        y3 = np.ones(len(rv), dtype=int)  # 1 = NO_EDGE
        y3[rv > thr] = 2  # UP
        y3[rv < -thr] = 0  # DOWN

        classes = np.unique(y3)
        if len(classes) < 2:
            self._scaler = None
            self._clf = None
            return self

        counts = np.bincount(y3, minlength=3).astype(float)
        self._class_priors = tuple(float(x / max(np.sum(counts), 1.0)) for x in counts)  # type: ignore[assignment]

        sc = StandardScaler()
        Xs = sc.fit_transform(Xv)
        clf = LogisticRegression(C=self.l2_c, max_iter=300)
        clf.fit(Xs, y3)
        self._scaler = sc
        self._clf = clf
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        """Returns (n, 3) simplex probabilities [p_down, p_no_edge, p_up]."""
        X_arr = np.asarray(X, dtype=float)
        n = len(X_arr)
        if self._scaler is None or self._clf is None:
            return np.tile(np.asarray(self._class_priors, dtype=float), (n, 1))
        raw = self._clf.predict_proba(self._scaler.transform(X_arr))
        out = np.zeros((n, 3), dtype=float)
        for col_idx, cls in enumerate(self._clf.classes_):
            out[:, int(cls)] = raw[:, col_idx]
        row_sums = np.maximum(out.sum(axis=1, keepdims=True), 1e-12)
        return out / row_sums


def compute_causal_regime_drift_scores(
    o: np.ndarray,
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
    *,
    train_end: int,
    precomputed_cp_prob: np.ndarray | None = None,
) -> dict[str, np.ndarray]:
    """Computes causal drift & regime exhaustion scores (BOCPD + HMM + RegimeDurationSurvival).

    HMM and Survival models are fitted strictly on bars [:train_end].
    """
    c = np.asarray(c, dtype=float)
    n = len(c)
    safe_c = np.maximum(c, 1e-12)
    ret = np.zeros(n, dtype=float)
    ret[1:] = np.diff(np.log(safe_c))

    w = 10
    cs1 = np.cumsum(np.insert(ret, 0, 0.0))
    cs2 = np.cumsum(np.insert(ret * ret, 0, 0.0))
    idx = np.arange(n)
    lo = np.maximum(0, idx - w + 1)
    cnt = np.maximum(idx - lo + 1, 1)
    m1 = (cs1[idx + 1] - cs1[lo]) / cnt
    m2 = (cs2[idx + 1] - cs2[lo]) / cnt
    vol = np.sqrt(np.maximum(m2 - m1 * m1, 0.0))
    abs_drift = np.abs(m1)

    if precomputed_cp_prob is not None:
        cp_prob = np.clip(np.asarray(precomputed_cp_prob[:n], dtype=float), 0.0, 1.0)
    else:
        bocpd = BayesianOnlineChangePointDetector()
        bocpd_out = bocpd.evaluate_series(ret)
        cp_prob = np.clip(np.asarray(bocpd_out["change_point_prob"], dtype=float), 0.0, 1.0)

    te = max(40, min(int(train_end), n))
    hmm = SimplifiedCausalHMM(n_states=3)
    hmm.fit(vol[:te], abs_drift[:te])
    hmm_out = hmm.filter_causal(vol, abs_drift)
    post = np.asarray(hmm_out["posteriors"], dtype=float)
    states = np.asarray(hmm_out["states"], dtype=int)
    hmm_instab = np.clip(post[:, -1], 0.0, 1.0) if post.ndim == 2 and post.shape[1] >= 1 else np.zeros(n)

    surv = RegimeDurationSurvival()
    durs, obs = RegimeDurationSurvival.extract_episodes(states[:te])
    surv.fit(durs, obs)

    hazard_arr = np.zeros(n, dtype=float)
    run_len = 1
    for t in range(n):
        if t > 0 and states[t] == states[t - 1]:
            run_len += 1
        else:
            run_len = 1
        hazard_arr[t] = float(np.clip(surv.hazard_at(run_len), 0.0, 1.0))

    drift_score = np.clip(0.45 * cp_prob + 0.35 * hmm_instab + 0.20 * hazard_arr, 0.0, 1.0)
    return {
        "bocpd_cp_prob": cp_prob,
        "hmm_instability_prob": hmm_instab,
        "regime_hazard": hazard_arr,
        "drift_score": drift_score,
    }


def evaluate_three_class_and_drift_curve(
    o: np.ndarray,
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
    *,
    payout: float = DEFAULT_PAYOUT,
    n_folds: int = 4,
    purge: int = 30,
    embargo: int = 30,
    no_edge_quantile: float = 0.30,
    min_coverage: float = MIN_OPERATIONAL_COVERAGE,
    block_size: int = 20,
    n_boot: int = 300,
    seed: int = 106,
) -> dict[str, Any]:
    """Compares EV80 x coverage curves: binary baseline vs 3-class (UP/DOWN/NO_EDGE) vs drift filter.

    Enforces coverage-collapse guard: points with coverage < min_coverage are flagged as
    REJECTED_COVERAGE_COLLAPSE and cannot qualify as discoveries.
    """
    o = np.asarray(o, dtype=float)
    h = np.asarray(h, dtype=float)
    l = np.asarray(l, dtype=float)
    c = np.asarray(c, dtype=float)
    n = len(c)
    if n < 200:
        raise ValueError(f"Series too short for 3-class/drift evaluation: {n}")

    X = extract_minimal_causal_features(o, h, l, c)
    safe_c = np.maximum(c, 1e-12)
    next_ret = np.full(n, np.nan, dtype=float)
    next_ret[:-1] = np.log(safe_c[1:] / safe_c[:-1])
    y_bin = np.full(n, -1, dtype=int)
    y_bin[:-1] = (c[1:] > c[:-1]).astype(int)

    fold_size = n // (n_folds + 1)

    oos_y: list[np.ndarray] = []
    oos_p_bin: list[np.ndarray] = []
    oos_p3: list[np.ndarray] = []
    oos_drift: list[np.ndarray] = []

    # BOCPD is strictly online/causal (no train fit); compute once for the series
    full_ret = np.zeros(n, dtype=float)
    full_ret[1:] = np.diff(np.log(safe_c))
    full_cp_prob = np.asarray(BayesianOnlineChangePointDetector().evaluate_series(full_ret)["change_point_prob"], dtype=float)

    for f in range(n_folds):
        train_end = fold_size * (f + 1) - purge
        test_start = fold_size * (f + 1) + embargo
        test_end = min(n - 1, fold_size * (f + 2))
        if train_end < 80 or test_start >= test_end:
            continue

        y_tr = y_bin[30:train_end]
        X_tr = X[30:train_end]
        r_tr = next_ret[30:train_end]
        valid_tr = (y_tr == 0) | (y_tr == 1)
        if int(np.sum(valid_tr)) < 60 or len(np.unique(y_tr[valid_tr])) < 2:
            continue

        sc = StandardScaler()
        clf_bin = LogisticRegression(C=0.1, max_iter=300)
        clf_bin.fit(sc.fit_transform(X_tr[valid_tr]), y_tr[valid_tr])
        p_bin_te = clf_bin.predict_proba(sc.transform(X[test_start:test_end]))[:, 1]

        m3 = ThreeClassNoEdgeModel(no_edge_quantile=no_edge_quantile, l2_c=0.1)
        m3.fit(X_tr[valid_tr], r_tr[valid_tr])
        p3_te = m3.predict_proba(X[test_start:test_end])

        drift_map = compute_causal_regime_drift_scores(
            o[:test_end], h[:test_end], l[:test_end], c[:test_end], train_end=train_end, precomputed_cp_prob=full_cp_prob
        )
        drift_tr_sorted = np.sort(drift_map["drift_score"][30:train_end])
        drift_te_raw = drift_map["drift_score"][test_start:test_end]
        drift_te = np.searchsorted(drift_tr_sorted, drift_te_raw, side="right") / max(len(drift_tr_sorted), 1)

        y_te = y_bin[test_start:test_end]
        valid_te = (y_te == 0) | (y_te == 1)
        if not np.any(valid_te):
            continue

        oos_y.append(y_te[valid_te])
        oos_p_bin.append(p_bin_te[valid_te])
        oos_p3.append(p3_te[valid_te])
        oos_drift.append(drift_te[valid_te])

    if not oos_y:
        return {
            "mode": FRONTIER_MODE,
            "real_orders": REAL_ORDERS,
            "live_execution": LIVE_EXECUTION,
            "n_total": 0,
            "curves": {},
            "verdict": "AGUARDAR",
        }

    y_all = np.concatenate(oos_y)
    p_bin_all = np.concatenate(oos_p_bin)
    p3_all = np.vstack(oos_p3)
    drift_all = np.concatenate(oos_drift)
    n_total = int(len(y_all))

    def _eval_mask(mask: np.ndarray, pred_dir: np.ndarray, label: str, s_offset: int) -> dict[str, Any]:
        idx_m = np.asarray(mask, dtype=bool)
        n_sel = int(np.sum(idx_m))
        cov = float(n_sel / n_total) if n_total > 0 else 0.0
        collapsed = bool(cov < min_coverage or n_sel < MIN_OPERATIONAL_SAMPLES)
        if n_sel == 0:
            return {
                "threshold_label": label,
                "n": 0,
                "coverage": 0.0,
                "win_rate": None,
                "ev80": None,
                "ev_lcb": None,
                "p_value": 1.0,
                "coverage_collapsed": True,
                "status": "REJECTED_COVERAGE_COLLAPSE",
            }
        hits = (pred_dir[idx_m] == y_all[idx_m]).astype(int)
        boot = moving_block_bootstrap_ev_lcb(
            hits,
            payout=payout,
            block_size=block_size,
            n_boot=n_boot,
            seed=seed + s_offset,
        )
        if collapsed:
            status = "REJECTED_COVERAGE_COLLAPSE"
        elif boot["ev"] is not None and boot["ev_lcb"] is not None and boot["ev"] > 0.0 and boot["ev_lcb"] > 0.0:
            status = "CANDIDATE_POSITIVE_LCB"
        else:
            status = "AGUARDAR"
        return {
            "threshold_label": label,
            "n": n_sel,
            "coverage": round(cov, 6),
            "win_rate": boot["win_rate"],
            "ev80": boot["ev"],
            "ev_lcb": boot["ev_lcb"],
            "p_value": boot["p_value"],
            "coverage_collapsed": collapsed,
            "status": status,
        }

    bin_conf = np.maximum(p_bin_all, 1.0 - p_bin_all)
    bin_pred = (p_bin_all >= 0.5).astype(int)
    bin_curve = [
        _eval_mask(bin_conf >= thr, bin_pred, f"bin_conf>={thr:.2f}", i)
        for i, thr in enumerate([0.50, 0.51, 0.52, 0.53, 0.55, 0.58])
    ]

    p_down, p_ne, p_up = p3_all[:, 0], p3_all[:, 1], p3_all[:, 2]
    pred3 = (p_up >= p_down).astype(int)
    dir_margin = np.abs(p_up - p_down)
    three_class_specs = [
        ("3c_all", np.ones(n_total, dtype=bool)),
        ("3c_ne<=0.40", p_ne <= 0.40),
        ("3c_ne<=0.35", p_ne <= 0.35),
        ("3c_ne<=0.30", p_ne <= 0.30),
        ("3c_ne<=0.25", p_ne <= 0.25),
        ("3c_ne<=0.30_margin>=0.05", (p_ne <= 0.30) & (dir_margin >= 0.05)),
    ]
    three_class_curve = [
        _eval_mask(m, pred3, lbl, 20 + i)
        for i, (lbl, m) in enumerate(three_class_specs)
    ]

    drift_qs = [1.0, 0.85, 0.70, 0.55, 0.40, 0.25]
    drift_curve = []
    for i, q_max in enumerate(drift_qs):
        cutoff = float(q_max) if q_max < 1.0 else 1.01
        mask = drift_all <= cutoff
        drift_curve.append(_eval_mask(mask, bin_pred, f"drift_q<={q_max:.2f}", 40 + i))

    all_points = bin_curve + three_class_curve + drift_curve
    valid_points = [pt for pt in all_points if not pt["coverage_collapsed"] and pt["ev80"] is not None]
    candidates = [pt for pt in valid_points if pt["status"] == "CANDIDATE_POSITIVE_LCB"]
    best_valid = max(valid_points, key=lambda x: float(x["ev80"])) if valid_points else None

    return {
        "mode": FRONTIER_MODE,
        "real_orders": REAL_ORDERS,
        "live_execution": LIVE_EXECUTION,
        "experimental_profile": experimental_profile_label(False),
        "n_total": n_total,
        "min_operational_coverage": min_coverage,
        "curves": {
            "binary_baseline": bin_curve,
            "three_class_no_edge": three_class_curve,
            "regime_drift_filter": drift_curve,
        },
        "best_valid_point": best_valid,
        "n_valid_positive_lcb": len(candidates),
        "verdict": "CANDIDATE_OFFLINE_REVIEW" if len(candidates) > 0 else "AGUARDAR",
    }
