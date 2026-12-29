"""
24/7 Continuous Automatic Online Loss-Learning Engine (Shadow-Only, R$ 0).

Runs directly inside the TITAN Python server with zero external API calls and zero cost:
- Every time ANY simulated trade settles as a LOSS (or WIN), records the causal loss
  fingerprint into persistent SQLite (shadow_loss_autopsy) and performs a strictly causal,
  bounded, L2-regularized online meta-reliability + Beta-Binomial pattern update.
- Strictly causal: uses ONLY candles and trade outcomes closed strictly before signal time
  (future_perturbation max_diff == 0.0).
- Never alters DECISION=AGUARDAR, REAL_ORDERS=0, or MARTINGALE=1.0x_HARD_BLOCKED.
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Sequence

ONLINE_LOSS_LEARNER_VERSION = "online-loss-learner-v1.0"

# Strictly bounded, regularized cross-asset online learning hyperparameters
# Updates BOTH shared global directional/feature weights across all Top 10 active X Global assets
# AND per-asset Beta-Binomial calibration on every closed loss (strictly causal, R$ 0).
DEFAULT_LR = 0.02
DEFAULT_L2_DECAY = 0.015
DEFAULT_W_MAX = 0.35
DEFAULT_BIAS_PRIOR = 0.20
DEFAULT_BIAS_MIN = -0.40
DEFAULT_BIAS_MAX = 0.60
DEFAULT_PRIOR_ALPHA = 6.0
DEFAULT_PRIOR_BETA = 6.0
DEFAULT_PATTERN_DECAY = 0.97
DEFAULT_PATTERN_MIN_NEFF = 8.0
DEFAULT_PATTERN_VETO_POST = 0.46
DEFAULT_META_VETO_FLOOR = 0.50
DEFAULT_MIN_UPDATES_FOR_META = 20

META_FEATURE_NAMES: tuple[str, ...] = (
    "tf3_agree",
    "gap_norm",
    "vol_abs",
    "pinbar_agree",
    "taker_agree",
    "recent_wr_delta",
)

LOSS_LEARNER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS shadow_loss_autopsy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    symbol TEXT NOT NULL,
    domain TEXT NOT NULL,
    interval TEXT NOT NULL,
    direction TEXT NOT NULL,
    basis_open_time_ms INTEGER NOT NULL,
    settled_at_ms INTEGER NOT NULL,
    epoch_ms INTEGER,
    hour_bucket INTEGER NOT NULL,
    open_gap_bps REAL NOT NULL,
    vol_regime TEXT NOT NULL,
    tf3_alignment TEXT NOT NULL,
    p_up_raw REAL,
    meta_reliability REAL,
    feature_json TEXT NOT NULL,
    loss_reason_tag TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_loss_autopsy_settled
    ON shadow_loss_autopsy(settled_at_ms DESC);
CREATE INDEX IF NOT EXISTS idx_loss_autopsy_sym_dir
    ON shadow_loss_autopsy(symbol, direction, settled_at_ms DESC);

CREATE TABLE IF NOT EXISTS shadow_loss_learner_weights (
    scope_key TEXT PRIMARY KEY,
    bias REAL NOT NULL,
    weights_json TEXT NOT NULL,
    losses_learned INTEGER NOT NULL DEFAULT 0,
    wins_learned INTEGER NOT NULL DEFAULT 0,
    vetoes_triggered INTEGER NOT NULL DEFAULT 0,
    updated_at_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS shadow_loss_pattern_stats (
    pattern_key TEXT PRIMARY KEY,
    alpha REAL NOT NULL,
    beta REAL NOT NULL,
    total_losses INTEGER NOT NULL DEFAULT 0,
    total_wins INTEGER NOT NULL DEFAULT 0,
    posterior_wr REAL NOT NULL,
    n_eff REAL NOT NULL,
    active_veto INTEGER NOT NULL DEFAULT 0,
    updated_at_ms INTEGER NOT NULL
);
"""


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, float(x)))))


def _clip(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


def extract_causal_fingerprint(
    candles: Sequence[dict[str, Any]],
    *,
    symbol: str,
    direction: str,
    basis_idx: int | None = None,
    recent_hits: Sequence[int] = (),
) -> dict[str, Any]:
    """
    Extract strictly causal loss/meta-reliability fingerprint using ONLY candles[0..basis_idx].
    Perturbing any candle after basis_idx produces 0.0 difference.
    """
    n = len(candles)
    if n == 0:
        return {
            "hour_bucket": 0,
            "open_gap_bps": 0.0,
            "vol_regime": "NORM",
            "tf3_alignment": "NEUT",
            "z_meta": [0.0] * len(META_FEATURE_NAMES),
            "pattern_keys": [f"{symbol}|{direction}"],
            "loss_reason_tag": "INSUFFICIENT_CANDLES",
        }
    idx = (n - 1) if basis_idx is None else max(0, min(int(basis_idx), n - 1))
    cur = candles[idx]
    prev = candles[idx - 1] if idx > 0 else cur

    o = float(cur.get("open", cur.get("close", 0.0)) or 0.0)
    h = float(cur.get("high", o) or o)
    l = float(cur.get("low", o) or o)
    c = float(cur.get("close", o) or o)
    prev_c = float(prev.get("close", o) or o)
    ts_ms = int(cur.get("open_time_ms", 0) or 0)
    hour_bucket = (ts_ms // 3_600_000 % 24) // 3 if ts_ms > 0 else 0

    # 1) Causal open gap in bps
    open_gap_bps = abs(o - prev_c) / max(abs(prev_c), 1e-12) * 10_000.0 if idx > 0 else 0.0
    gap_norm = min(open_gap_bps / 3.0, 3.0)
    gap_tag = "GAP_HI" if open_gap_bps > 2.0 else "GAP_OK"

    # 2) Causal volatility z-score over last up to 30 closed bars
    win_start = max(1, idx - 29)
    rets: list[float] = []
    for k in range(win_start, idx + 1):
        c0 = float(candles[k - 1].get("close", 0.0) or 0.0)
        c1 = float(candles[k].get("close", 0.0) or 0.0)
        if c0 > 1e-12 and c1 > 1e-12:
            rets.append(abs((c1 - c0) / c0))
    if len(rets) >= 5:
        mean_r = sum(rets) / len(rets)
        var_r = sum((x - mean_r) ** 2 for x in rets) / len(rets)
        std_r = math.sqrt(max(var_r, 1e-12))
        vol_z = _clip((rets[-1] - mean_r) / std_r, -3.0, 3.0)
    else:
        vol_z = 0.0
    vol_regime = "HIGH" if vol_z > 1.0 else ("LOW" if vol_z < -0.7 else "NORM")

    # 3) Causal 3-TF alignment (1m close vs 15-bar and 60-bar causal closed returns)
    dir_sign = 1.0 if direction in ("CALL", "UP") else (-1.0 if direction in ("PUT", "DOWN") else 0.0)
    c_15 = float(candles[max(0, idx - 15)].get("close", c) or c)
    c_60 = float(candles[max(0, idx - 60)].get("close", c) or c)
    r15 = (c - c_15) / max(abs(c_15), 1e-12) * 100.0
    r60 = (c - c_60) / max(abs(c_60), 1e-12) * 100.0
    tf3_raw = _clip(math.tanh(r15 * 4.0) + math.tanh(r60 * 2.0), -2.0, 2.0)
    tf3_agree = _clip(tf3_raw * dir_sign, -2.0, 2.0)
    tf3_alignment = "ALIGNED" if tf3_agree > 0.2 else ("COUNTER" if tf3_agree < -0.2 else "NEUT")

    # 4) Causal exhaustion pinbar rejection
    rng = max(h - l, 1e-12)
    body = abs(c - o)
    upper_wick = max(0.0, h - max(o, c))
    lower_wick = max(0.0, min(o, c) - l)
    pinbar_raw = 0.0
    if body / rng < 0.35:
        if lower_wick / rng >= 0.50:
            pinbar_raw = 1.0
        elif upper_wick / rng >= 0.50:
            pinbar_raw = -1.0
    pinbar_agree = pinbar_raw * dir_sign

    # 5) Causal taker/candle-pressure imbalance
    vol = float(cur.get("volume", 0.0) or 0.0)
    tbv = cur.get("taker_buy_base_vol")
    if tbv is not None and vol > 1e-12:
        ti = _clip(2.0 * (float(tbv) / vol) - 1.0, -1.0, 1.0)
    else:
        ti = _clip((c - o) / rng, -1.0, 1.0)
    taker_agree = ti * dir_sign

    # 6) Causal recent asset hit-rate delta
    if len(recent_hits) >= 3:
        rec_delta = (sum(1 for x in recent_hits if x) / len(recent_hits)) - 0.5
    else:
        rec_delta = 0.0

    z_meta = [
        round(tf3_agree, 6),
        round(gap_norm, 6),
        round(abs(vol_z), 6),
        round(pinbar_agree, 6),
        round(taker_agree, 6),
        round(rec_delta, 6),
    ]

    norm_dir = "CALL" if dir_sign > 0 else ("PUT" if dir_sign < 0 else "ABSTAIN")
    pattern_keys = [
        f"{symbol}|{norm_dir}",
        f"{symbol}|{vol_regime}|{norm_dir}",
        f"{tf3_alignment}|{norm_dir}",
        f"{gap_tag}|{norm_dir}",
        f"H{hour_bucket}|{norm_dir}",
    ]

    # Primary human-readable causal loss reason tag
    if open_gap_bps > 2.0:
        reason_tag = "HIGH_OPEN_GAP"
    elif tf3_alignment == "COUNTER":
        reason_tag = "COUNTER_3TF_TREND"
    elif vol_regime == "HIGH":
        reason_tag = "HIGH_VOL_SPIKE"
    elif taker_agree < -0.35:
        reason_tag = "OPPOSING_FLOW"
    else:
        reason_tag = "NORMAL_NOISE_REVERSAL"

    return {
        "hour_bucket": int(hour_bucket),
        "open_gap_bps": round(open_gap_bps, 4),
        "vol_regime": vol_regime,
        "tf3_alignment": tf3_alignment,
        "z_meta": z_meta,
        "pattern_keys": pattern_keys,
        "loss_reason_tag": reason_tag,
    }


class OnlineLossLearner:
    """
    Persistent, strictly causal, bounded, L2-regularized 24/7 online loss-learning engine.
    Backed by the existing shadow_learning.db SQLite connection.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        lock: threading.Lock | None = None,
        *,
        scope_key: str = "global_1m",
        lr: float = DEFAULT_LR,
        l2_decay: float = DEFAULT_L2_DECAY,
        w_max: float = DEFAULT_W_MAX,
        prior_alpha: float = DEFAULT_PRIOR_ALPHA,
        prior_beta: float = DEFAULT_PRIOR_BETA,
        pattern_decay: float = DEFAULT_PATTERN_DECAY,
        pattern_min_neff: float = DEFAULT_PATTERN_MIN_NEFF,
        pattern_veto_post: float = DEFAULT_PATTERN_VETO_POST,
        meta_veto_floor: float = DEFAULT_META_VETO_FLOOR,
        min_updates_for_meta: int = DEFAULT_MIN_UPDATES_FOR_META,
    ) -> None:
        self._conn = conn
        self._lock = lock or threading.Lock()
        self.scope_key = scope_key
        self.lr = float(lr)
        self.l2_decay = float(l2_decay)
        self.w_max = float(w_max)
        self.prior_alpha = float(prior_alpha)
        self.prior_beta = float(prior_beta)
        self.pattern_decay = float(pattern_decay)
        self.pattern_min_neff = float(pattern_min_neff)
        self.pattern_veto_post = float(pattern_veto_post)
        self.meta_veto_floor = float(meta_veto_floor)
        self.min_updates_for_meta = int(min_updates_for_meta)
        with self._lock:
            self._conn.executescript(LOSS_LEARNER_SCHEMA_SQL)
            self._ensure_weight_row_locked(int(time.time() * 1000))
            self._conn.commit()

    def _ensure_weight_row_locked(self, now_ms: int) -> tuple[float, list[float], int, int, int]:
        row = self._conn.execute(
            """SELECT bias, weights_json, losses_learned, wins_learned, vetoes_triggered
               FROM shadow_loss_learner_weights WHERE scope_key=?""",
            (self.scope_key,),
        ).fetchone()
        if row is not None:
            try:
                weights = [float(x) for x in json.loads(str(row["weights_json"]))]
            except Exception:
                weights = [0.0] * len(META_FEATURE_NAMES)
            if len(weights) != len(META_FEATURE_NAMES):
                weights = [0.0] * len(META_FEATURE_NAMES)
            return (
                float(row["bias"]),
                weights,
                int(row["losses_learned"]),
                int(row["wins_learned"]),
                int(row["vetoes_triggered"]),
            )
        zeros = [0.0] * len(META_FEATURE_NAMES)
        self._conn.execute(
            """INSERT OR IGNORE INTO shadow_loss_learner_weights
               (scope_key, bias, weights_json, losses_learned, wins_learned, vetoes_triggered, updated_at_ms)
               VALUES (?,?,?,?,?,?,?)""",
            (self.scope_key, DEFAULT_BIAS_PRIOR, json.dumps(zeros), 0, 0, 0, now_ms),
        )
        return DEFAULT_BIAS_PRIOR, zeros, 0, 0, 0

    def evaluate_signal(
        self,
        fingerprint: dict[str, Any],
        *,
        record_veto_counter: bool = True,
    ) -> dict[str, Any]:
        """Strictly causal read-only evaluation of a candidate signal BEFORE bar t+1 opens."""
        z_meta = [float(x) for x in fingerprint.get("z_meta", [0.0] * len(META_FEATURE_NAMES))]
        if len(z_meta) != len(META_FEATURE_NAMES):
            z_meta = [0.0] * len(META_FEATURE_NAMES)
        pkeys = list(fingerprint.get("pattern_keys", []))

        with self._lock:
            now_ms = int(time.time() * 1000)
            bias, weights, losses_n, wins_n, vetoes_n = self._ensure_weight_row_locked(now_ms)
            p_meta = _sigmoid(bias + sum(wi * zi for wi, zi in zip(weights, z_meta)))

            worst_post = 1.0
            worst_key: str | None = None
            for k in pkeys:
                row = self._conn.execute(
                    "SELECT posterior_wr, n_eff FROM shadow_loss_pattern_stats WHERE pattern_key=?",
                    (k,),
                ).fetchone()
                if row is not None:
                    post = float(row["posterior_wr"])
                    neff = float(row["n_eff"])
                    if neff >= self.pattern_min_neff and post < self.pattern_veto_post and post < worst_post:
                        worst_post = post
                        worst_key = k

            vetoed = False
            veto_reason: str | None = None
            if worst_key is not None:
                vetoed = True
                veto_reason = f"PATTERN_LOSS_VETO:{worst_key}({worst_post * 100.0:.1f}%)"
            elif (losses_n + wins_n) >= self.min_updates_for_meta and p_meta < self.meta_veto_floor:
                vetoed = True
                veto_reason = f"META_RELIABILITY_VETO({p_meta * 100.0:.1f}%)"

            if vetoed and record_veto_counter:
                self._conn.execute(
                    """UPDATE shadow_loss_learner_weights
                       SET vetoes_triggered = vetoes_triggered + 1, updated_at_ms = ?
                       WHERE scope_key = ?""",
                    (now_ms, self.scope_key),
                )

        return {
            "meta_reliability": round(p_meta, 6),
            "vetoed": vetoed,
            "veto_reason": veto_reason,
            "loss_reason_tag": str(fingerprint.get("loss_reason_tag", "NORMAL_NOISE_REVERSAL")),
        }

    def record_closed_trade(
        self,
        *,
        source: str,
        symbol: str,
        domain: str,
        interval: str,
        direction: str,
        won: bool,
        basis_open_time_ms: int,
        settled_at_ms: int,
        fingerprint: dict[str, Any],
        p_up_raw: float | None = None,
        epoch_ms: int | None = None,
    ) -> dict[str, Any]:
        """
        Strictly causal online learning update called ONLY when a simulated trade closes.
        - Records full causal autopsy into shadow_loss_autopsy on every LOSS.
        - Updates bounded L2-regularized online meta-weights and Beta-Binomial pattern posteriors.
        """
        if direction not in ("CALL", "PUT", "UP", "DOWN"):
            return {"updated": False, "reason": "NON_DIRECTIONAL"}
        norm_dir = "CALL" if direction in ("CALL", "UP") else "PUT"
        z_meta = [float(x) for x in fingerprint.get("z_meta", [0.0] * len(META_FEATURE_NAMES))]
        if len(z_meta) != len(META_FEATURE_NAMES):
            z_meta = [0.0] * len(META_FEATURE_NAMES)
        pkeys = list(fingerprint.get("pattern_keys", [f"{symbol}|{norm_dir}"]))

        with self._lock:
            bias, weights, losses_n, wins_n, vetoes_n = self._ensure_weight_row_locked(settled_at_ms)
            p_meta = _sigmoid(bias + sum(wi * zi for wi, zi in zip(weights, z_meta)))
            y = 1.0 if won else 0.0
            err = y - p_meta

            # Bounded L2-regularized SGD update
            new_bias = _clip(
                (1.0 - self.l2_decay) * bias + self.l2_decay * DEFAULT_BIAS_PRIOR + self.lr * err,
                DEFAULT_BIAS_MIN,
                DEFAULT_BIAS_MAX,
            )
            new_weights = [
                round(_clip((1.0 - self.l2_decay) * wi + self.lr * err * zi, -self.w_max, self.w_max), 6)
                for wi, zi in zip(weights, z_meta)
            ]
            new_losses = losses_n + (0 if won else 1)
            new_wins = wins_n + (1 if won else 0)

            self._conn.execute(
                """UPDATE shadow_loss_learner_weights
                   SET bias=?, weights_json=?, losses_learned=?, wins_learned=?, updated_at_ms=?
                   WHERE scope_key=?""",
                (round(new_bias, 6), json.dumps(new_weights), new_losses, new_wins, settled_at_ms, self.scope_key),
            )

            # Exponentially decayed Beta-Binomial pattern updates
            for k in pkeys:
                row = self._conn.execute(
                    """SELECT alpha, beta, total_losses, total_wins
                       FROM shadow_loss_pattern_stats WHERE pattern_key=?""",
                    (k,),
                ).fetchone()
                if row is None:
                    a, b, tl, tw = self.prior_alpha, self.prior_beta, 0, 0
                else:
                    a = float(row["alpha"])
                    b = float(row["beta"])
                    tl = int(row["total_losses"])
                    tw = int(row["total_wins"])
                ex_a = max(0.0, a - self.prior_alpha) * self.pattern_decay
                ex_b = max(0.0, b - self.prior_beta) * self.pattern_decay
                if won:
                    ex_a += 1.0
                    tw += 1
                else:
                    ex_b += 1.0
                    tl += 1
                na = self.prior_alpha + ex_a
                nb = self.prior_beta + ex_b
                post = na / max(na + nb, 1e-9)
                neff = max(0.0, (na + nb) - (self.prior_alpha + self.prior_beta))
                active_veto = 1 if (neff >= self.pattern_min_neff and post < self.pattern_veto_post) else 0
                self._conn.execute(
                    """INSERT INTO shadow_loss_pattern_stats
                       (pattern_key, alpha, beta, total_losses, total_wins, posterior_wr, n_eff, active_veto, updated_at_ms)
                       VALUES (?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(pattern_key) DO UPDATE SET
                           alpha=excluded.alpha,
                           beta=excluded.beta,
                           total_losses=excluded.total_losses,
                           total_wins=excluded.total_wins,
                           posterior_wr=excluded.posterior_wr,
                           n_eff=excluded.n_eff,
                           active_veto=excluded.active_veto,
                           updated_at_ms=excluded.updated_at_ms""",
                    (k, round(na, 6), round(nb, 6), tl, tw, round(post, 6), round(neff, 4), active_veto, settled_at_ms),
                )

            # Persist full causal autopsy row on EVERY LOSS
            if not won:
                self._conn.execute(
                    """INSERT INTO shadow_loss_autopsy (
                           source, symbol, domain, interval, direction,
                           basis_open_time_ms, settled_at_ms, epoch_ms,
                           hour_bucket, open_gap_bps, vol_regime, tf3_alignment,
                           p_up_raw, meta_reliability, feature_json, loss_reason_tag
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        str(source),
                        str(symbol),
                        str(domain),
                        str(interval),
                        norm_dir,
                        int(basis_open_time_ms),
                        int(settled_at_ms),
                        int(epoch_ms) if epoch_ms is not None else None,
                        int(fingerprint.get("hour_bucket", 0)),
                        float(fingerprint.get("open_gap_bps", 0.0)),
                        str(fingerprint.get("vol_regime", "NORM")),
                        str(fingerprint.get("tf3_alignment", "NEUT")),
                        float(p_up_raw) if p_up_raw is not None else None,
                        round(p_meta, 6),
                        json.dumps(dict(zip(META_FEATURE_NAMES, z_meta))),
                        str(fingerprint.get("loss_reason_tag", "NORMAL_NOISE_REVERSAL")),
                    ),
                )

        return {
            "updated": True,
            "won": bool(won),
            "meta_reliability": round(p_meta, 6),
            "losses_learned": new_losses,
            "wins_learned": new_wins,
        }

    def status(self, *, epoch_ms: int | None = None, limit_recent: int = 20) -> dict[str, Any]:
        """Read-only summary of the 24/7 online loss-learning engine for API/UI."""
        with self._lock:
            now_ms = int(time.time() * 1000)
            bias, weights, losses_n, wins_n, vetoes_n = self._ensure_weight_row_locked(now_ms)
            autopsy_total = int(
                self._conn.execute("SELECT COUNT(*) FROM shadow_loss_autopsy").fetchone()[0]
            )
            if epoch_ms is not None:
                autopsy_epoch = int(
                    self._conn.execute(
                        "SELECT COUNT(*) FROM shadow_loss_autopsy WHERE settled_at_ms >= ?",
                        (int(epoch_ms),),
                    ).fetchone()[0]
                )
            else:
                autopsy_epoch = autopsy_total

            top_patterns = [
                {
                    "pattern_key": str(r["pattern_key"]),
                    "posterior_wr": round(float(r["posterior_wr"]), 4),
                    "n_eff": round(float(r["n_eff"]), 2),
                    "total_losses": int(r["total_losses"]),
                    "total_wins": int(r["total_wins"]),
                    "active_veto": bool(int(r["active_veto"])),
                }
                for r in self._conn.execute(
                    """SELECT pattern_key, posterior_wr, n_eff, total_losses, total_wins, active_veto
                       FROM shadow_loss_pattern_stats
                       WHERE total_losses > 0
                       ORDER BY active_veto DESC, posterior_wr ASC, total_losses DESC
                       LIMIT 12"""
                ).fetchall()
            ]
            active_veto_count = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM shadow_loss_pattern_stats WHERE active_veto = 1"
                ).fetchone()[0]
            )
            recent_autopsies = [
                {
                    "id": int(r["id"]),
                    "source": str(r["source"]),
                    "symbol": str(r["symbol"]),
                    "domain": str(r["domain"]),
                    "interval": str(r["interval"]),
                    "direction": str(r["direction"]),
                    "settled_at_ms": int(r["settled_at_ms"]),
                    "hour_bucket": int(r["hour_bucket"]),
                    "open_gap_bps": round(float(r["open_gap_bps"]), 2),
                    "vol_regime": str(r["vol_regime"]),
                    "tf3_alignment": str(r["tf3_alignment"]),
                    "meta_reliability": float(r["meta_reliability"]) if r["meta_reliability"] is not None else None,
                    "loss_reason_tag": str(r["loss_reason_tag"]),
                }
                for r in self._conn.execute(
                    """SELECT id, source, symbol, domain, interval, direction, settled_at_ms,
                              hour_bucket, open_gap_bps, vol_regime, tf3_alignment,
                              meta_reliability, loss_reason_tag
                       FROM shadow_loss_autopsy
                       ORDER BY settled_at_ms DESC, id DESC
                       LIMIT ?""",
                    (max(1, min(int(limit_recent), 100)),),
                ).fetchall()
            ]

        return {
            "enabled": True,
            "version": ONLINE_LOSS_LEARNER_VERSION,
            "cross_asset_learning": True,
            "shared_global_weights": True,
            "per_asset_calibration": True,
            "active_asset_cap": 10,
            "xglobal_only_mode": True,
            "binance_enabled": False,
            "mode": "SHADOW_ONLY_24_7",
            "decision": "AGUARDAR",
            "real_orders": 0,
            "cost_brl": 0.0,
            "martingale": "1.0x_HARD_BLOCKED",
            "strictly_causal": True,
            "epoch_ms": epoch_ms,
            "cross_asset_learning": True,
            "shared_global_weights": True,
            "per_asset_calibration": True,
            "active_asset_cap": 10,
            "xglobal_only_mode": True,
            "binance_enabled": False,
            "losses_analyzed_total": autopsy_total,
            "losses_analyzed_epoch": autopsy_epoch,
            "losses_learned_total": losses_n,
            "wins_learned_total": wins_n,
            "total_closed_learned": losses_n + wins_n,
            "vetoes_triggered": vetoes_n,
            "active_veto_patterns_count": active_veto_count,
            "bounded_weights": {
                "bias": round(bias, 6),
                **{k: round(v, 6) for k, v in zip(META_FEATURE_NAMES, weights)},
            },
            "hyperparameters": {
                "lr": self.lr,
                "l2_decay": self.l2_decay,
                "w_max": self.w_max,
                "pattern_decay": self.pattern_decay,
                "pattern_min_neff": self.pattern_min_neff,
                "pattern_veto_post": self.pattern_veto_post,
                "meta_veto_floor": self.meta_veto_floor,
            },
            "top_active_avoidance_patterns": top_patterns,
            "recent_loss_autopsies": recent_autopsies,
        }

    def compact_summary(self, *, epoch_ms: int | None = None) -> dict[str, Any]:
        st = self.status(epoch_ms=epoch_ms, limit_recent=5)
        return {
            "enabled": True,
            "version": ONLINE_LOSS_LEARNER_VERSION,
            "losses_analyzed_total": st["losses_analyzed_total"],
            "losses_analyzed_epoch": st["losses_analyzed_epoch"],
            "total_closed_learned": st["total_closed_learned"],
            "vetoes_triggered": st["vetoes_triggered"],
            "active_veto_patterns_count": st["active_veto_patterns_count"],
            "top_active_avoidance_patterns": st["top_active_avoidance_patterns"][:5],
        }


def consult_online_loss_veto_readonly(
    db_path: str | Path,
    fingerprint: dict[str, Any],
    *,
    scope_key: str = "global_1m",
) -> dict[str, Any]:
    """Consulta somente leitura do veto do OnlineLossLearner. Não grava nada.

    consulted=False significa que o learner não pôde ser lido; isso NÃO é aprovação.
    """
    path = Path(db_path)
    if not path.is_file():
        return {"consulted": False, "vetoed": None, "reason": "ONLINE_LOSS_LEARNER_UNAVAILABLE"}
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return {"consulted": False, "vetoed": None, "reason": "ONLINE_LOSS_LEARNER_UNAVAILABLE"}
    try:
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "shadow_loss_pattern_stats" not in tables or "shadow_loss_learner_weights" not in tables:
            return {"consulted": False, "vetoed": None, "reason": "ONLINE_LOSS_LEARNER_UNAVAILABLE"}
        z_meta = [float(x) for x in fingerprint.get("z_meta", [0.0] * len(META_FEATURE_NAMES))]
        if len(z_meta) != len(META_FEATURE_NAMES):
            z_meta = [0.0] * len(META_FEATURE_NAMES)
        pkeys = list(fingerprint.get("pattern_keys", []))
        row = conn.execute(
            "SELECT bias, weights_json, losses_learned, wins_learned FROM shadow_loss_learner_weights WHERE scope_key=?",
            (scope_key,),
        ).fetchone()
        if row is None:
            bias, weights, losses_n, wins_n = 0.0, [0.0] * len(META_FEATURE_NAMES), 0, 0
        else:
            bias = float(row["bias"])
            try:
                weights = [float(x) for x in json.loads(row["weights_json"])]
            except (TypeError, ValueError, json.JSONDecodeError):
                weights = [0.0] * len(META_FEATURE_NAMES)
            if len(weights) != len(META_FEATURE_NAMES):
                weights = [0.0] * len(META_FEATURE_NAMES)
            losses_n = int(row["losses_learned"] or 0)
            wins_n = int(row["wins_learned"] or 0)
        p_meta = _sigmoid(bias + sum(wi * zi for wi, zi in zip(weights, z_meta)))
        worst_post = 1.0
        worst_key = None
        for k in pkeys:
            prow = conn.execute(
                "SELECT posterior_wr, n_eff FROM shadow_loss_pattern_stats WHERE pattern_key=?",
                (k,),
            ).fetchone()
            if prow is None:
                continue
            post = float(prow["posterior_wr"])
            neff = float(prow["n_eff"])
            if neff >= DEFAULT_PATTERN_MIN_NEFF and post < DEFAULT_PATTERN_VETO_POST and post < worst_post:
                worst_post = post
                worst_key = k
        vetoed = False
        reason = None
        if worst_key is not None:
            vetoed = True
            reason = f"PATTERN_LOSS_VETO:{worst_key}({worst_post * 100.0:.1f}%)"
        elif (losses_n + wins_n) >= DEFAULT_MIN_UPDATES_FOR_META and p_meta < DEFAULT_META_VETO_FLOOR:
            vetoed = True
            reason = f"META_RELIABILITY_VETO({p_meta * 100.0:.1f}%)"
        return {
            "consulted": True,
            "vetoed": vetoed,
            "reason": reason,
            "meta_reliability": round(p_meta, 6),
            "pattern_keys": pkeys,
        }
    except sqlite3.Error:
        return {"consulted": False, "vetoed": None, "reason": "ONLINE_LOSS_LEARNER_UNAVAILABLE"}
    finally:
        conn.close()
