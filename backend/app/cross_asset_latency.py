"""Dependência Causal Entre Ativos, Auditoria de Latência e Microestrutura OHLCV — Ciclos 77–78.

Regras estritas:
- Cross-asset causal coupling PROÍBE correlações contemporâneas (lag_k=0 gera ValueError).
- Suporta explicitamente k>=1 (M1/M5/M15) e k>=2 (M1), além de baseline permutado temporalmente.
- Separa event_time, arrival_time, processing_time e decision_time; NUNCA inventa arrival_time ausente.
- Microestrutura OHLCV usa apenas features causais normalizadas e declara explicitamente que
  OHLCV não permite reconstruir order book, bid/ask ou fluxo real de ordens.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np


class CrossAssetCausalCoupler:
    """Constrói matrizes de features estritamente defasadas entre os 10 ativos XGlobal OTC."""

    def __init__(self, *, lag_k: int = 1) -> None:
        if isinstance(lag_k, bool) or not isinstance(lag_k, int) or lag_k < 1:
            raise ValueError("Contemporaneous k=0 cross-asset coupling is strictly prohibited; use lag_k >= 1.")
        self.lag_k = int(lag_k)

    def build_lagged_features(
        self,
        *,
        target_symbol: str,
        timestamps_ms: np.ndarray,
        close_by_symbol: Mapping[str, np.ndarray],
        interval_ms: int,
    ) -> dict[str, Any]:
        ts = np.asarray(timestamps_ms, dtype=np.int64)
        n = len(ts)
        peers = sorted(s for s in close_by_symbol.keys() if s != target_symbol)
        if n == 0 or not peers:
            return {
                "features": np.zeros((n, 4), dtype=float),
                "feature_names": [
                    f"peer_mean_ret_k{self.lag_k}",
                    f"peer_disp_ret_k{self.lag_k}",
                    f"peer_pos_ratio_k{self.lag_k}",
                    f"peer_max_abs_ret_k{self.lag_k}",
                ],
                "lag_k": self.lag_k,
                "aligned_timestamps": True,
                "n_peers": len(peers),
            }

        k = self.lag_k
        peer_rets = np.full((n, len(peers)), np.nan, dtype=float)
        # Verify strict chronological monotonicity & contiguous lag spacing
        diffs = np.diff(ts) if n > 1 else np.array([], dtype=np.int64)
        aligned = bool(np.all(diffs > 0)) if len(diffs) > 0 else True

        for p_idx, sym in enumerate(peers):
            c = np.asarray(close_by_symbol[sym], dtype=float)
            if len(c) != n:
                raise ValueError(f"Unaligned series length for peer {sym}: {len(c)} != {n}")
            # At decision time t (candle closed at ts[t]), peer info is strictly from t - k (return from t-k-1 to t-k)
            for t in range(k + 1, n):
                if (ts[t] - ts[t - k]) < k * interval_ms:
                    continue
                prev_c = c[t - k - 1]
                lag_c = c[t - k]
                if prev_c > 0.0 and lag_c > 0.0 and np.isfinite(prev_c) and np.isfinite(lag_c):
                    peer_rets[t, p_idx] = (lag_c - prev_c) / prev_c

        mean_ret = np.zeros(n, dtype=float)
        disp_ret = np.zeros(n, dtype=float)
        pos_ratio = np.full(n, 0.5, dtype=float)
        max_abs = np.zeros(n, dtype=float)

        for t in range(n):
            row = peer_rets[t]
            valid = row[np.isfinite(row)]
            if len(valid) > 0:
                mean_ret[t] = float(np.mean(valid))
                disp_ret[t] = float(np.std(valid))
                pos_ratio[t] = float(np.mean(valid > 0.0))
                max_abs[t] = float(np.max(np.abs(valid)))

        feats = np.column_stack([mean_ret, disp_ret, pos_ratio, max_abs])
        return {
            "features": feats,
            "feature_names": [
                f"peer_mean_ret_k{k}",
                f"peer_disp_ret_k{k}",
                f"peer_pos_ratio_k{k}",
                f"peer_max_abs_ret_k{k}",
            ],
            "lag_k": k,
            "aligned_timestamps": aligned,
            "n_peers": len(peers),
        }

    @staticmethod
    def temporal_permutation_baseline(features: np.ndarray, *, seed: int = 77, min_shift: int = 50) -> np.ndarray:
        """Aplica deslocamento circular temporal para destruição causal (controle de permutação)."""
        X = np.asarray(features, dtype=float)
        n = len(X)
        if n <= 2:
            return X.copy()
        rng = np.random.default_rng(seed)
        low = min(min_shift, max(1, n // 4))
        high = max(low + 1, n - low)
        shift = int(rng.integers(low, high))
        return np.roll(X, shift=shift, axis=0)


@dataclass(frozen=True)
class LatencyTimingRecord:
    event_time_ms: int
    arrival_time_ms: int | None
    processing_time_ms: int | None
    decision_time_ms: int | None
    arrival_time_available: bool


class LatencyAsymmetryAuditor:
    """Audita disponibilidade real de timestamps de latência sem jamais inventar arrival_time."""

    REQUIRED_LATENCY_COLUMNS = ("arrival_time_ms", "received_at_ms", "ingest_ts_ms")

    @classmethod
    def audit_csv_schema_for_arrival_time(cls, columns: Sequence[str]) -> dict[str, Any]:
        cols = [str(c).strip() for c in columns]
        found = [c for c in cols if c in cls.REQUIRED_LATENCY_COLUMNS]
        available = len(found) > 0
        return {
            "columns": cols,
            "arrival_time_available": available,
            "matched_columns": found,
            "limitation": (
                None
                if available
                else "ARRIVAL_TIME_NOT_PRESENT_IN_HISTORICAL_OHLCV_CSV_DO_NOT_FABRICATE"
            ),
        }

    @staticmethod
    def audit_observation_latencies(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        entry_offsets: list[int] = []
        settle_delays: list[int] = []
        arrival_present = 0
        tf_ms = {"1m": 60_000, "5m": 300_000, "15m": 900_000}

        for r in records:
            if r.get("arrival_time_ms") is not None:
                arrival_present += 1
            tf = str(r.get("timeframe", "1m"))
            iv = tf_ms.get(tf, 60_000)
            b_ms = r.get("bucket_ms")
            d_ms = r.get("decided_at_ms")
            due_ms = r.get("due_at_ms")
            s_ms = r.get("settled_at_ms")
            if isinstance(b_ms, int) and isinstance(d_ms, int):
                entry_offsets.append(d_ms - (b_ms + iv))
            if isinstance(due_ms, int) and isinstance(s_ms, int):
                settle_delays.append(s_ms - due_ms)

        def _stats(vals: list[int]) -> dict[str, float | int | None]:
            if not vals:
                return {"n": 0, "mean_ms": None, "median_ms": None, "p95_ms": None}
            arr = np.asarray(vals, dtype=float)
            return {
                "n": int(len(arr)),
                "mean_ms": round(float(np.mean(arr)), 2),
                "median_ms": round(float(np.median(arr)), 2),
                "p95_ms": round(float(np.percentile(arr, 95)), 2),
            }

        return {
            "total_records": len(records),
            "arrival_time_present_count": arrival_present,
            "arrival_time_available": arrival_present > 0,
            "decision_vs_candle_close": _stats(entry_offsets),
            "settlement_vs_due": _stats(settle_delays),
        }


def compute_causal_ohlcv_microstructure(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    *,
    window: int = 20,
) -> dict[str, Any]:
    """Calcula features causais e normalizadas de microestrutura OHLCV.

    Limitação explícita: OHLCV não permite reconstruir order book, bid/ask ou fluxo real de ordens.
    """
    o = np.asarray(opens, dtype=float)
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    c = np.asarray(closes, dtype=float)
    n = len(c)
    if not (len(o) == len(h) == len(l) == n):
        raise ValueError("OHLC arrays must have identical length.")

    rng = np.maximum(h - l, 1e-12)
    upper_wick = np.maximum(0.0, h - np.maximum(o, c))
    lower_wick = np.maximum(0.0, np.minimum(o, c) - l)
    body = c - o

    wick_asymmetry = (lower_wick - upper_wick) / rng
    clv = ((c - l) - (h - c)) / rng  # in [-1, 1]
    body_to_range = body / rng
    upper_wick_ratio = upper_wick / rng
    lower_wick_ratio = lower_wick / rng
    norm_range = rng / np.maximum(np.abs(c), 1e-12)

    # Strictly causal trailing range ratio
    w = max(2, int(window))
    local_range_ratio = np.ones(n, dtype=float)
    csum = np.cumsum(norm_range)
    for t in range(n):
        start = max(0, t - w + 1)
        count = t - start + 1
        mean_r = (csum[t] - (csum[start - 1] if start > 0 else 0.0)) / count
        local_range_ratio[t] = norm_range[t] / max(mean_r, 1e-12)

    feats = np.column_stack(
        [
            wick_asymmetry,
            clv,
            body_to_range,
            upper_wick_ratio,
            lower_wick_ratio,
            norm_range,
            local_range_ratio,
        ]
    )
    return {
        "features": np.nan_to_num(feats, nan=0.0, posinf=0.0, neginf=0.0),
        "feature_names": [
            "wick_asymmetry",
            "clv",
            "body_to_range",
            "upper_wick_ratio",
            "lower_wick_ratio",
            "norm_range",
            "local_range_ratio",
        ],
        "order_book_reconstructible": False,
        "limitation": "OHLCV_ONLY_CANNOT_RECONSTRUCT_ORDER_BOOK_BID_ASK_OR_TRUE_ORDER_FLOW",
    }
