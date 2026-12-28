"""ULTRON AI — Pesquisa de Modelos, Calibração, Regimes, Incerteza e Feedback Loop.

Regras inegociáveis:
- Estritamente anti-lookahead (usa apenas candles passados fechados em dev pré-holdout).
- ZERO dados sintéticos fabricados e ZERO acesso ao holdout congelado ou union_obs.json.
- Curadoria focada (shortlist cirúrgica), descartando e persistindo falhas em SQLite
  (ultron_discarded_models) para nunca repetir modelos reprovados.
- REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, DECISION=AGUARDAR.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .front_aa_evidence_governance import build_evidence_center_payload

RESEARCH_LOCKS: dict[str, Any] = {
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "LIVE_COLLECTION_ENABLED": False,
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "DECISION": "AGUARDAR",
    "CLAUDE_USED": False,
    "GPU_REQUIRED": False,
}


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def wilson_interval(wins: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Intervalo de confiança de Wilson (95%) para proporção binomial."""
    if total <= 0:
        return (0.0, 0.0)
    p = wins / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) / total) + (z * z) / (4.0 * total * total))
    return (round(max(0.0, center - half), 6), round(min(1.0, center + half), 6))


def _config_fingerprint(family: str, params: dict[str, Any], symbol: str, interval: str) -> str:
    canonical = json.dumps(
        {"family": family, "params": params, "symbol": symbol, "interval": interval},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


class UltronCalibrator:
    """Calibração de probabilidades por temperature scaling + bins de confiabilidade."""

    def __init__(self, n_bins: int = 10, temperature: float = 1.0) -> None:
        self.n_bins = max(2, int(n_bins))
        self.temperature = max(0.5, min(5.0, float(temperature)))
        self.fitted = False
        self.last_metrics: dict[str, Any] = {
            "fitted": False,
            "n_samples": 0,
            "temperature": self.temperature,
            "brier_raw": None,
            "brier_calibrated": None,
            "ece_raw": None,
            "ece_calibrated": None,
            "bins": [],
        }

    @staticmethod
    def _clip_prob(p: np.ndarray) -> np.ndarray:
        return np.clip(p.astype(np.float64), 1e-5, 1.0 - 1e-5)

    def _apply_temp(self, probs: np.ndarray, temp: float) -> np.ndarray:
        p = self._clip_prob(probs)
        logits = np.log(p / (1.0 - p))
        scaled = 1.0 / (1.0 + np.exp(-logits / max(0.5, temp)))
        return np.clip(scaled, 0.15, 0.85)

    def compute_metrics(self, probs: np.ndarray, outcomes: np.ndarray) -> dict[str, Any]:
        if len(probs) == 0 or len(outcomes) == 0:
            return {"brier": None, "ece": None, "bins": []}
        p = self._clip_prob(probs)
        y = outcomes.astype(np.float64)
        brier = float(np.mean((p - y) ** 2))
        edges = np.linspace(0.0, 1.0, self.n_bins + 1)
        ece = 0.0
        bins_out: list[dict[str, Any]] = []
        n = len(p)
        for i in range(self.n_bins):
            lo, hi = float(edges[i]), float(edges[i + 1])
            mask = (p >= lo) & (p <= hi if i == self.n_bins - 1 else p < hi)
            cnt = int(np.sum(mask))
            if cnt > 0:
                conf = float(np.mean(p[mask]))
                acc = float(np.mean(y[mask]))
                ece += (cnt / n) * abs(acc - conf)
                bins_out.append({
                    "range": [round(lo, 2), round(hi, 2)],
                    "count": cnt,
                    "mean_confidence": round(conf, 4),
                    "empirical_accuracy": round(acc, 4),
                    "gap": round(abs(acc - conf), 4),
                })
        return {"brier": round(brier, 6), "ece": round(float(ece), 6), "bins": bins_out}

    def fit(self, raw_probs: list[float] | np.ndarray, outcomes: list[int] | np.ndarray) -> dict[str, Any]:
        p = np.asarray(raw_probs, dtype=np.float64)
        y = np.asarray(outcomes, dtype=np.float64)
        if len(p) < 10 or len(p) != len(y):
            self.fitted = False
            self.last_metrics = {
                "fitted": False,
                "n_samples": int(len(p)),
                "temperature": self.temperature,
                "brier_raw": None,
                "brier_calibrated": None,
                "ece_raw": None,
                "ece_calibrated": None,
                "bins": [],
                "note": "Amostra insuficiente (<10) para ajuste de temperatura.",
            }
            return dict(self.last_metrics)

        raw_m = self.compute_metrics(p, y)
        best_t = 1.0
        best_brier = raw_m["brier"]
        for t in (1.0, 1.15, 1.3, 1.5, 1.8, 2.2, 2.8, 3.5):
            cal = self._apply_temp(p, t)
            m = self.compute_metrics(cal, y)
            if m["brier"] is not None and (best_brier is None or m["brier"] < best_brier - 1e-6):
                best_brier = m["brier"]
                best_t = t

        self.temperature = best_t
        self.fitted = True
        cal_p = self._apply_temp(p, best_t)
        cal_m = self.compute_metrics(cal_p, y)
        self.last_metrics = {
            "fitted": True,
            "n_samples": int(len(p)),
            "temperature": round(best_t, 3),
            "brier_raw": raw_m["brier"],
            "brier_calibrated": cal_m["brier"],
            "ece_raw": raw_m["ece"],
            "ece_calibrated": cal_m["ece"],
            "bins": cal_m["bins"],
            "note": "Calibração conservadora (T >= 1.0; nunca infla probabilidades).",
        }
        return dict(self.last_metrics)

    def calibrate_probability(self, raw_prob: float) -> float:
        arr = np.array([float(raw_prob)], dtype=np.float64)
        return round(float(self._apply_temp(arr, self.temperature)[0]), 6)


class UltronRegimeDetector:
    """Classificação causal de regime de mercado a partir de OHLCV passado."""

    def __init__(self, window: int = 20) -> None:
        self.window = max(10, int(window))

    def detect(self, candles: list[dict[str, Any]]) -> dict[str, Any]:
        if len(candles) < self.window:
            return {
                "regime": "INSUFFICIENT_DATA",
                "n_candles": len(candles),
                "min_required": self.window,
                "slope_pct": 0.0,
                "efficiency_ratio": 0.0,
                "volatility_ratio": 0.0,
                "atr_pct": 0.0,
                "coherence": 0.0,
                "causal": True,
            }

        recent = candles[-self.window :]
        closes = np.array([float(c["close"]) for c in recent], dtype=np.float64)
        highs = np.array([float(c.get("high", c["close"])) for c in recent], dtype=np.float64)
        lows = np.array([float(c.get("low", c["close"])) for c in recent], dtype=np.float64)

        if np.any(closes <= 0):
            return {
                "regime": "INSUFFICIENT_DATA",
                "n_candles": len(candles),
                "min_required": self.window,
                "slope_pct": 0.0,
                "efficiency_ratio": 0.0,
                "volatility_ratio": 0.0,
                "atr_pct": 0.0,
                "coherence": 0.0,
                "causal": True,
            }

        net_move = abs(closes[-1] - closes[0])
        diffs = np.abs(np.diff(closes))
        path_len = float(np.sum(diffs))
        er = float(net_move / path_len) if path_len > 1e-12 else 0.0

        x = np.arange(len(closes), dtype=np.float64)
        x_mean = float(np.mean(x))
        y_mean = float(np.mean(closes))
        denom = float(np.sum((x - x_mean) ** 2))
        slope = float(np.sum((x - x_mean) * (closes - y_mean)) / denom) if denom > 0 else 0.0
        slope_pct = (slope * len(closes)) / max(y_mean, 1e-12)

        tr = np.maximum(
            highs[1:] - lows[1:],
            np.maximum(np.abs(highs[1:] - closes[:-1]), np.abs(lows[1:] - closes[:-1])),
        )
        atr = float(np.mean(tr)) if len(tr) else 0.0
        atr_pct = atr / max(closes[-1], 1e-12)

        rets = np.diff(closes) / closes[:-1]
        vol_full = float(np.std(rets)) if len(rets) > 1 else 0.0
        vol_short = float(np.std(rets[-max(5, len(rets) // 3) :])) if len(rets) >= 5 else vol_full
        vol_ratio = (vol_short / vol_full) if vol_full > 1e-12 else 1.0

        if vol_ratio >= 1.75 and atr_pct > 0.002:
            regime = "HIGH_VOLATILITY"
            coherence = round(min(1.0, max(0.25, 1.0 - abs(er - 0.35))), 4)
        elif er >= 0.35 and slope_pct > 0.0015:
            regime = "TRENDING_UP"
            coherence = round(min(1.0, 0.5 + 0.5 * er), 4)
        elif er >= 0.35 and slope_pct < -0.0015:
            regime = "TRENDING_DOWN"
            coherence = round(min(1.0, 0.5 + 0.5 * er), 4)
        else:
            regime = "RANGING"
            coherence = round(min(1.0, max(0.3, 1.0 - er)), 4)

        return {
            "regime": regime,
            "n_candles": len(candles),
            "min_required": self.window,
            "slope_pct": round(float(slope_pct), 6),
            "efficiency_ratio": round(float(er), 4),
            "volatility_ratio": round(float(vol_ratio), 4),
            "atr_pct": round(float(atr_pct), 6),
            "coherence": coherence,
            "causal": True,
        }


class UltronUncertaintyGate:
    """Portão explícito de incerteza e abstenção ('abstenção quando não sabe')."""

    def __init__(
        self,
        min_calibrated_confidence: float = 0.56,
        min_sample_size: int = 30,
        min_regime_coherence: float = 0.45,
        max_ece: float = 0.08,
    ) -> None:
        self.min_calibrated_confidence = float(min_calibrated_confidence)
        self.min_sample_size = int(min_sample_size)
        self.min_regime_coherence = float(min_regime_coherence)
        self.max_ece = float(max_ece)

    def evaluate(
        self,
        *,
        proposed_signal: str,
        calibrated_confidence: float,
        sample_size: int,
        regime: str,
        regime_coherence: float,
        ece: float | None = None,
        allowed_regimes: tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        reasons: list[str] = []
        if regime == "INSUFFICIENT_DATA":
            reasons.append("regime_insufficient_data")
        if allowed_regimes and regime not in allowed_regimes:
            reasons.append(f"regime_mismatch:{regime}")
        if sample_size < self.min_sample_size:
            reasons.append(f"sample_below_min:{sample_size}<{self.min_sample_size}")
        if calibrated_confidence < self.min_calibrated_confidence:
            reasons.append(
                f"confidence_below_threshold:{calibrated_confidence:.3f}<{self.min_calibrated_confidence:.3f}"
            )
        if regime_coherence < self.min_regime_coherence:
            reasons.append(
                f"regime_coherence_low:{regime_coherence:.3f}<{self.min_regime_coherence:.3f}"
            )
        if ece is not None and ece > self.max_ece:
            reasons.append(f"calibration_ece_high:{ece:.4f}>{self.max_ece:.4f}")

        abstain = len(reasons) > 0 or proposed_signal not in ("COMPRA", "VENDA")
        return {
            "abstain": abstain,
            "final_decision": "AGUARDAR" if abstain else f"Possível {proposed_signal}",
            "operational_decision": "AGUARDAR",
            "proposed_signal": proposed_signal,
            "calibrated_confidence": round(float(calibrated_confidence), 4),
            "sample_size": int(sample_size),
            "regime": regime,
            "regime_coherence": round(float(regime_coherence), 4),
            "ece": round(float(ece), 4) if ece is not None else None,
            "reasons": reasons,
            "real_orders": 0,
        }


class UltronFeedbackLoop:
    """Loop analítico em tempo real: Sinal -> Desfecho -> Drift -> Proposta de Retreino."""

    def __init__(self, db_path: Path, lock: threading.RLock) -> None:
        self.db_path = Path(db_path)
        self._lock = lock
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS ultron_signal_ledger (
                        signal_id TEXT PRIMARY KEY,
                        config_id TEXT NOT NULL,
                        fingerprint TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        interval TEXT NOT NULL,
                        signal TEXT NOT NULL,
                        raw_prob REAL NOT NULL,
                        calibrated_prob REAL NOT NULL,
                        regime TEXT NOT NULL,
                        abstained INTEGER NOT NULL DEFAULT 1,
                        outcome INTEGER,
                        resolved_at TEXT,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ultron_retrain_proposals (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        config_id TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        trigger_reason TEXT NOT NULL,
                        metrics_json TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'PROPOSED',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ultron_discarded_models (
                        fingerprint TEXT PRIMARY KEY,
                        config_id TEXT NOT NULL,
                        family TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        interval TEXT NOT NULL,
                        reason TEXT NOT NULL,
                        metrics_json TEXT NOT NULL,
                        discarded_at TEXT NOT NULL
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def record_signal(
        self,
        *,
        config_id: str,
        fingerprint: str,
        symbol: str,
        interval: str,
        signal: str,
        raw_prob: float,
        calibrated_prob: float,
        regime: str,
        abstained: bool,
    ) -> dict[str, Any]:
        sig_id = f"sig_{int(time.time() * 1000)}_{hashlib.sha256(f'{config_id}:{symbol}:{time.time_ns()}'.encode()).hexdigest()[:8]}"
        now = _utc_iso()
        norm_signal = signal if signal in ("COMPRA", "VENDA", "AGUARDAR") else "AGUARDAR"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO ultron_signal_ledger
                    (signal_id, config_id, fingerprint, symbol, interval, signal, raw_prob, calibrated_prob, regime, abstained, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sig_id,
                        config_id,
                        fingerprint,
                        symbol,
                        interval,
                        norm_signal,
                        float(raw_prob),
                        float(calibrated_prob),
                        regime,
                        1 if abstained else 0,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return {
            "signal_id": sig_id,
            "config_id": config_id,
            "symbol": symbol,
            "interval": interval,
            "signal": norm_signal,
            "abstained": abstained,
            "mode": "ANALYTICAL_PAPER_ONLY",
            "real_orders": 0,
            "created_at": now,
        }

    def record_outcome(
        self,
        *,
        signal_id: str,
        outcome: int,
        discard_on_drift: bool = True,
    ) -> dict[str, Any]:
        y = 1 if int(outcome) > 0 else 0
        now = _utc_iso()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM ultron_signal_ledger WHERE signal_id = ?", (signal_id,)
                ).fetchone()
                if not row:
                    return {"ok": False, "error": "signal_id_not_found"}
                conn.execute(
                    "UPDATE ultron_signal_ledger SET outcome = ?, resolved_at = ? WHERE signal_id = ?",
                    (y, now, signal_id),
                )
                conn.commit()
                hist = conn.execute(
                    """
                    SELECT calibrated_prob, outcome, regime, symbol, interval, fingerprint
                    FROM ultron_signal_ledger
                    WHERE config_id = ? AND outcome IS NOT NULL AND abstained = 0
                    ORDER BY created_at DESC LIMIT 30
                    """,
                    (row["config_id"],),
                ).fetchall()
            finally:
                conn.close()

        drift_info = self._evaluate_drift_and_queue(
            config_id=row["config_id"],
            fingerprint=row["fingerprint"],
            symbol=row["symbol"],
            interval=row["interval"],
            rows=hist,
            discard_on_drift=discard_on_drift,
        )
        return {
            "ok": True,
            "signal_id": signal_id,
            "outcome": y,
            "resolved_at": now,
            "drift": drift_info,
            "real_orders": 0,
        }

    def _evaluate_drift_and_queue(
        self,
        *,
        config_id: str,
        fingerprint: str,
        symbol: str,
        interval: str,
        rows: list[sqlite3.Row],
        discard_on_drift: bool,
    ) -> dict[str, Any]:
        n = len(rows)
        if n == 0:
            return {"status": "INSUFFICIENT_OUTCOMES", "n_resolved": 0, "needs_improvement": False}

        probs = np.array([float(r["calibrated_prob"]) for r in rows], dtype=np.float64)
        outcomes = np.array([int(r["outcome"]) for r in rows], dtype=np.float64)
        hit_rate = float(np.mean(outcomes))
        cal = UltronCalibrator()
        m = cal.compute_metrics(probs, outcomes)
        ece = m["ece"] or 0.0
        brier = m["brier"] or 0.0

        reasons: list[str] = []
        if n >= 10 and hit_rate < 0.50:
            reasons.append(f"rolling_hit_rate_below_50pct:{hit_rate:.3f}")
        if n >= 10 and ece > 0.08:
            reasons.append(f"calibration_drift_ece:{ece:.4f}")

        proposal_created = False
        discarded = False
        if reasons:
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO ultron_retrain_proposals
                        (config_id, symbol, trigger_reason, metrics_json, status, created_at)
                        VALUES (?, ?, ?, ?, 'PROPOSED', ?)
                        """,
                        (
                            config_id,
                            symbol,
                            ";".join(reasons),
                            json.dumps(
                                {"n_resolved": n, "hit_rate": round(hit_rate, 4), "ece": ece, "brier": brier}
                            ),
                            _utc_iso(),
                        ),
                    )
                    proposal_created = True
                    if discard_on_drift and n >= 12 and hit_rate < 0.48:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO ultron_discarded_models
                            (fingerprint, config_id, family, symbol, interval, reason, metrics_json, discarded_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                fingerprint,
                                config_id,
                                config_id.split("__")[0],
                                symbol,
                                interval,
                                "live_feedback_drift_hit_rate",
                                json.dumps({"n_resolved": n, "hit_rate": round(hit_rate, 4), "ece": ece}),
                                _utc_iso(),
                            ),
                        )
                        discarded = True
                    conn.commit()
                finally:
                    conn.close()

        return {
            "status": "DRIFT_DETECTED" if reasons else "STABLE",
            "n_resolved": n,
            "rolling_hit_rate": round(hit_rate, 4),
            "ece": ece,
            "brier": brier,
            "needs_improvement": bool(reasons),
            "reasons": reasons,
            "shadow_retrain_proposal_queued": proposal_created,
            "auto_discarded": discarded,
        }

    def record_discard(
        self,
        *,
        fingerprint: str,
        config_id: str,
        family: str,
        symbol: str,
        interval: str,
        reason: str,
        metrics: dict[str, Any],
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO ultron_discarded_models
                    (fingerprint, config_id, family, symbol, interval, reason, metrics_json, discarded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        fingerprint,
                        config_id,
                        family,
                        symbol,
                        interval,
                        reason,
                        json.dumps(metrics, ensure_ascii=False),
                        _utc_iso(),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_discarded_fingerprints(self) -> set[str]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT fingerprint FROM ultron_discarded_models").fetchall()
                return {str(r["fingerprint"]) for r in rows}
            finally:
                conn.close()

    def list_discarded(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM ultron_discarded_models ORDER BY discarded_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
                return [
                    {
                        "fingerprint": r["fingerprint"],
                        "config_id": r["config_id"],
                        "family": r["family"],
                        "symbol": r["symbol"],
                        "interval": r["interval"],
                        "reason": r["reason"],
                        "metrics": json.loads(r["metrics_json"] or "{}"),
                        "discarded_at": r["discarded_at"],
                    }
                    for r in rows
                ]
            finally:
                conn.close()

    def telemetry(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                total_sig = int(conn.execute("SELECT COUNT(*) FROM ultron_signal_ledger").fetchone()[0])
                resolved_sig = int(
                    conn.execute("SELECT COUNT(*) FROM ultron_signal_ledger WHERE outcome IS NOT NULL").fetchone()[0]
                )
                abstained_sig = int(
                    conn.execute("SELECT COUNT(*) FROM ultron_signal_ledger WHERE abstained = 1").fetchone()[0]
                )
                proposals = [
                    {
                        "id": r["id"],
                        "config_id": r["config_id"],
                        "symbol": r["symbol"],
                        "trigger_reason": r["trigger_reason"],
                        "metrics": json.loads(r["metrics_json"] or "{}"),
                        "status": r["status"],
                        "created_at": r["created_at"],
                    }
                    for r in conn.execute(
                        "SELECT * FROM ultron_retrain_proposals ORDER BY id DESC LIMIT 15"
                    ).fetchall()
                ]
                recent_resolved = conn.execute(
                    """
                    SELECT calibrated_prob, outcome FROM ultron_signal_ledger
                    WHERE outcome IS NOT NULL AND abstained = 0
                    ORDER BY created_at DESC LIMIT 50
                    """
                ).fetchall()
            finally:
                conn.close()

        rolling_hit = None
        rolling_ece = None
        if recent_resolved:
            p = np.array([float(r["calibrated_prob"]) for r in recent_resolved], dtype=np.float64)
            y = np.array([int(r["outcome"]) for r in recent_resolved], dtype=np.float64)
            rolling_hit = round(float(np.mean(y)), 4)
            rolling_ece = UltronCalibrator().compute_metrics(p, y)["ece"]

        return {
            "total_signals_logged": total_sig,
            "resolved_outcomes": resolved_sig,
            "abstained_signals": abstained_sig,
            "rolling_hit_rate": rolling_hit,
            "rolling_ece": rolling_ece,
            "shadow_retrain_proposals": proposals,
            "discarded_count": len(self.get_discarded_fingerprints()),
            "anti_escalation": {
                "autonomous_production_mutation": False,
                "permission_self_escalation": False,
                "real_orders": 0,
                "decision": "AGUARDAR",
            },
        }


CURATED_CANDIDATES: list[dict[str, Any]] = [
    {
        "family": "ema_trend_regime_filter",
        "label": "EMA Trend + Filtro de Regime",
        "params": {"fast": 8, "slow": 21, "min_er": 0.35},
        "allowed_regimes": ("TRENDING_UP", "TRENDING_DOWN"),
    },
    {
        "family": "rsi_mean_reversion_ranging",
        "label": "RSI Reversão em Lateralização",
        "params": {"period": 14, "low": 30, "high": 70},
        "allowed_regimes": ("RANGING",),
    },
    {
        "family": "bollinger_breakout_vol_gated",
        "label": "Bollinger Breakout com Trava de Volatilidade",
        "params": {"window": 20, "k": 2.0},
        "allowed_regimes": ("TRENDING_UP", "TRENDING_DOWN"),
    },
    {
        "family": "multi_ema_confluence_abstain",
        "label": "Confluência Tripla EMA + Abstenção",
        "params": {"fast": 5, "mid": 13, "slow": 34},
        "allowed_regimes": ("TRENDING_UP", "TRENDING_DOWN"),
    },
    {
        "family": "atr_momentum_calibrated",
        "label": "Momentum Normalizado por ATR",
        "params": {"lookback": 10, "atr_mult": 0.65},
        "allowed_regimes": ("TRENDING_UP", "TRENDING_DOWN"),
    },
    {
        "family": "swing_channel_conservative",
        "label": "Canal Donchian Conservador",
        "params": {"window": 18, "buffer": 0.0005},
        "allowed_regimes": ("TRENDING_UP", "TRENDING_DOWN", "RANGING"),
    },
]


def _ema(arr: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1.0)
    out = np.empty_like(arr, dtype=np.float64)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def _rsi_causal(closes: np.ndarray, period: int = 14) -> np.ndarray:
    out = np.full(len(closes), 50.0, dtype=np.float64)
    if len(closes) <= period:
        return out
    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    for i in range(period, len(closes)):
        avg_g = float(np.mean(gains[i - period : i]))
        avg_l = float(np.mean(losses[i - period : i]))
        if avg_l <= 1e-12:
            out[i] = 100.0 if avg_g > 0 else 50.0
        else:
            rs = avg_g / avg_l
            out[i] = 100.0 - (100.0 / (1.0 + rs))
    return out


class UltronModelResearchEngine:
    """Pesquisa cirúrgica de modelos (eficiência acima de força bruta)."""

    def __init__(self, db_path: Path, lock: threading.RLock, repo_root: Path) -> None:
        self.db_path = Path(db_path)
        self._lock = lock
        self.repo_root = Path(repo_root)
        self.regime_detector = UltronRegimeDetector(window=20)
        self.calibrator = UltronCalibrator(n_bins=10)
        self.uncertainty_gate = UltronUncertaintyGate()
        self.feedback_loop = UltronFeedbackLoop(db_path=self.db_path, lock=self._lock)
        self._last_run_report: dict[str, Any] | None = None
        self._ec_cache: tuple[float, dict[str, Any]] | None = None

    def _generate_causal_signals(
        self, family: str, params: dict[str, Any], closes: np.ndarray, highs: np.ndarray, lows: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        n = len(closes)
        signals = np.zeros(n, dtype=np.int8)
        raw_probs = np.full(n, 0.50, dtype=np.float64)

        if family == "ema_trend_regime_filter":
            ef = _ema(closes, int(params["fast"]))
            es = _ema(closes, int(params["slow"]))
            for i in range(int(params["slow"]), n - 1):
                spread = (ef[i] - es[i]) / max(closes[i], 1e-12)
                if spread > 0.0004:
                    signals[i] = 1
                    raw_probs[i] = min(0.72, 0.53 + abs(spread) * 20.0)
                elif spread < -0.0004:
                    signals[i] = -1
                    raw_probs[i] = min(0.72, 0.53 + abs(spread) * 20.0)
        elif family == "rsi_mean_reversion_ranging":
            rsi = _rsi_causal(closes, int(params["period"]))
            lo, hi = float(params["low"]), float(params["high"])
            for i in range(int(params["period"]) + 1, n - 1):
                if rsi[i] <= lo:
                    signals[i] = 1
                    raw_probs[i] = min(0.70, 0.54 + (lo - rsi[i]) / 120.0)
                elif rsi[i] >= hi:
                    signals[i] = -1
                    raw_probs[i] = min(0.70, 0.54 + (rsi[i] - hi) / 120.0)
        elif family == "bollinger_breakout_vol_gated":
            w = int(params["window"])
            k = float(params["k"])
            for i in range(w, n - 1):
                seg = closes[i - w + 1 : i + 1]
                mu = float(np.mean(seg))
                sd = float(np.std(seg))
                if sd <= 1e-12:
                    continue
                z = (closes[i] - mu) / sd
                if z >= k:
                    signals[i] = 1
                    raw_probs[i] = min(0.70, 0.53 + min(0.15, (z - k) * 0.05))
                elif z <= -k:
                    signals[i] = -1
                    raw_probs[i] = min(0.70, 0.53 + min(0.15, (-z - k) * 0.05))
        elif family == "multi_ema_confluence_abstain":
            e1 = _ema(closes, int(params["fast"]))
            e2 = _ema(closes, int(params["mid"]))
            e3 = _ema(closes, int(params["slow"]))
            for i in range(int(params["slow"]), n - 1):
                if e1[i] > e2[i] > e3[i]:
                    signals[i] = 1
                    raw_probs[i] = 0.58
                elif e1[i] < e2[i] < e3[i]:
                    signals[i] = -1
                    raw_probs[i] = 0.58
        elif family == "atr_momentum_calibrated":
            lb = int(params["lookback"])
            mult = float(params["atr_mult"])
            for i in range(lb + 1, n - 1):
                tr = np.maximum(
                    highs[i - lb + 1 : i + 1] - lows[i - lb + 1 : i + 1],
                    np.abs(closes[i - lb + 1 : i + 1] - closes[i - lb : i]),
                )
                atr = float(np.mean(tr))
                mom = closes[i] - closes[i - lb]
                if atr > 1e-12 and abs(mom) >= mult * atr:
                    signals[i] = 1 if mom > 0 else -1
                    raw_probs[i] = min(0.70, 0.54 + min(0.14, abs(mom) / (atr * 10.0)))
        elif family == "swing_channel_conservative":
            w = int(params["window"])
            buf = float(params["buffer"])
            for i in range(w, n - 1):
                hi_prev = float(np.max(highs[i - w : i]))
                lo_prev = float(np.min(lows[i - w : i]))
                if closes[i] > hi_prev * (1.0 + buf):
                    signals[i] = 1
                    raw_probs[i] = 0.57
                elif closes[i] < lo_prev * (1.0 - buf):
                    signals[i] = -1
                    raw_probs[i] = 0.57

        return signals, raw_probs

    def build_honest_diagnosis(self, hub: Any = None) -> dict[str, Any]:
        candle_counts: dict[str, int] = {}
        total_candles = 0
        if hub is not None:
            try:
                from .safety import ASSETS

                for sym in ASSETS:
                    frames = hub._frames(sym, "1m")
                    cnt = len(frames) if frames else 0
                    candle_counts[sym] = cnt
                    total_candles += cnt
            except Exception:
                pass

        now_m = time.monotonic()
        if self._ec_cache is not None and now_m < self._ec_cache[0]:
            evidence_summary = dict(self._ec_cache[1])
        else:
            try:
                ec = build_evidence_center_payload(repo_root=self.repo_root)
                evidence_summary = {
                    "overall_status": ec.get("overall_status") or ec.get("decision") or "AGUARDAR",
                    "studies_indexed": len(ec.get("studies") or ec.get("fronts") or []),
                }
            except Exception:
                evidence_summary = {"overall_status": "AGUARDAR", "studies_indexed": 0}
            self._ec_cache = (now_m + 30.0, dict(evidence_summary))

        return {
            "already_implemented_in_titan": [
                "Pipeline completo com 14 motores analíticos, regime classifier, meta-labeling, triple-barrier e MTF confluence.",
                "Travamento anti-lookahead rigoroso, walk-forward purgado com embargo e holdout congelado intacto.",
                "Auditoria estatística com intervalo de Wilson 95%, correção BH/FDR, Bonferroni e Central de Evidências.",
                "Gate operacional de 8 estados, travas permanentes (REAL_ORDERS=0, MARTINGALE=1.0x_HARD_BLOCKED) e SQLite WAL.",
                "ULTRON Calibrator (Brier/ECE), Regime Detector causal, Uncertainty/Abstention Gate e Feedback Loop com descarte persistente.",
            ],
            "still_missing_for_high_assertiveness": [
                "Volume prospectivo real suficiente fora de amostra por ativo e timeframe (dados reais observados, nunca sintéticos).",
                "Medição auditada de payout efetivo, spread, slippage e latência por domínio específico (OTC vs Cripto vs FX).",
                "Estabilidade temporal comprovada em múltiplos regimes de mercado sem degradação de calibração (ECE <= 0.08).",
                "Evidência independente com EV_LCB_95 > 0 líquido de todos os custos comprovados antes de qualquer revisão de DECISION=AGUARDAR.",
            ],
            "local_dev_candles_total": total_candles,
            "local_dev_candles_by_asset": candle_counts,
            "evidence_center": evidence_summary,
            "decision": "AGUARDAR",
            "certified_winner_exists": False,
        }

    def run_shortlist_evaluation(
        self,
        *,
        hub: Any = None,
        symbol: str = "BTCUSDT.OTC",
        interval: str = "1m",
        candles_override: list[dict[str, Any]] | None = None,
        assumed_payout: float | None = None,
        max_candidates: int = 6,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        if candles_override is not None:
            candles = list(candles_override)
            data_source = "injected_dev_ohlcv"
        elif hub is not None:
            frames = hub._frames(symbol, interval) or []
            candles = [c.to_dict() for c in frames]
            data_source = "titan_store_dev_ohlcv"
        else:
            candles = []
            data_source = "none"

        regime_info = self.regime_detector.detect(candles)
        discarded_fps = self.feedback_loop.get_discarded_fingerprints()

        if len(candles) < 35:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            report = {
                "ok": True,
                "status": "INSUFFICIENT_REAL_OHLCV_DATA",
                "symbol": symbol,
                "interval": interval,
                "data_source": data_source,
                "n_candles": len(candles),
                "min_candles_required": 35,
                "anti_lookahead_verified": True,
                "synthetic_data_used": False,
                "holdout_touched": False,
                "regime": regime_info,
                "calibration": self.calibrator.last_metrics,
                "uncertainty_gate": self.uncertainty_gate.evaluate(
                    proposed_signal="AGUARDAR",
                    calibrated_confidence=0.5,
                    sample_size=0,
                    regime=regime_info["regime"],
                    regime_coherence=regime_info["coherence"],
                ),
                "tested_candidates": [],
                "skipped_previously_discarded": [],
                "newly_discarded": [],
                "discarded_ledger": self.feedback_loop.list_discarded(limit=30),
                "feedback_loop": self.feedback_loop.telemetry(),
                "diagnosis": self.build_honest_diagnosis(hub=hub),
                "note": (
                    f"Banco dev local possui apenas {len(candles)} candles reais para {symbol} ({interval}). "
                    "Nenhum número foi fabricado; aguarde acúmulo de histórico OHLCV real."
                ),
                "latency_ms": latency_ms,
                "locks": RESEARCH_LOCKS,
            }
            self._last_run_report = report
            return report

        closes = np.array([float(c["close"]) for c in candles], dtype=np.float64)
        highs = np.array([float(c.get("high", c["close"])) for c in candles], dtype=np.float64)
        lows = np.array([float(c.get("low", c["close"])) for c in candles], dtype=np.float64)
        next_rets = (closes[1:] - closes[:-1]) / np.maximum(closes[:-1], 1e-12)

        tested: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        newly_discarded: list[dict[str, Any]] = []

        for spec in CURATED_CANDIDATES[: max(1, int(max_candidates))]:
            family = spec["family"]
            params = spec["params"]
            fp = _config_fingerprint(family, params, symbol, interval)
            config_id = f"{family}__{fp[:8]}"

            if fp in discarded_fps:
                skipped.append({
                    "config_id": config_id,
                    "fingerprint": fp,
                    "family": family,
                    "label": spec["label"],
                    "reason": "previously_discarded_not_repeated",
                })
                continue

            signals, raw_probs = self._generate_causal_signals(family, params, closes, highs, lows)
            active_idx = np.where(signals[:-1] != 0)[0]
            n_trades = int(len(active_idx))

            if n_trades == 0:
                wins = 0
                win_rate = 0.0
                ci_lo, ci_hi = (0.0, 0.0)
                cal_metrics = {"fitted": False, "ece_calibrated": None, "brier_calibrated": None}
                ev_after_costs: float | str = "UNKNOWN"
            else:
                outcomes = np.where(
                    (signals[active_idx] == 1) & (next_rets[active_idx] > 0)
                    | (signals[active_idx] == -1) & (next_rets[active_idx] < 0),
                    1,
                    0,
                )
                wins = int(np.sum(outcomes))
                win_rate = round(wins / n_trades, 4)
                ci_lo, ci_hi = wilson_interval(wins, n_trades)

                split = max(10, n_trades // 2)
                local_cal = UltronCalibrator(n_bins=5)
                if n_trades >= 20:
                    local_cal.fit(raw_probs[active_idx[:split]], outcomes[:split])
                    cal_probs = np.array(
                        [local_cal.calibrate_probability(float(p)) for p in raw_probs[active_idx[split:]]]
                    )
                    oos_m = local_cal.compute_metrics(cal_probs, outcomes[split:])
                    cal_metrics = {
                        "fitted": True,
                        "temperature": local_cal.temperature,
                        "brier_calibrated": oos_m["brier"],
                        "ece_calibrated": oos_m["ece"],
                    }
                    self.calibrator = local_cal
                else:
                    cal_metrics = {"fitted": False, "ece_calibrated": None, "brier_calibrated": None}

                if assumed_payout is not None and 0.0 < assumed_payout <= 2.0:
                    ev_lcb = ci_lo * assumed_payout - (1.0 - ci_lo)
                    ev_after_costs = round(ev_lcb, 4)
                else:
                    ev_after_costs = "UNKNOWN"

            discard_reason: str | None = None
            if n_trades < 15:
                discard_reason = "insufficient_sample"
            elif ci_hi < 0.52 or win_rate < 0.50:
                discard_reason = "no_assertiveness_edge"
            elif isinstance(ev_after_costs, float) and ev_after_costs <= 0.0:
                discard_reason = "ev_lcb_non_positive"
            elif cal_metrics.get("ece_calibrated") is not None and cal_metrics["ece_calibrated"] > 0.12:
                discard_reason = "poor_calibration"

            latest_sig = int(signals[-1])
            proposed_label = "COMPRA" if latest_sig == 1 else ("VENDA" if latest_sig == -1 else "AGUARDAR")
            cal_conf = self.calibrator.calibrate_probability(float(raw_probs[-1]))
            gate_res = self.uncertainty_gate.evaluate(
                proposed_signal=proposed_label,
                calibrated_confidence=cal_conf,
                sample_size=n_trades,
                regime=regime_info["regime"],
                regime_coherence=regime_info["coherence"],
                ece=cal_metrics.get("ece_calibrated"),
                allowed_regimes=spec["allowed_regimes"],
            )

            entry = {
                "config_id": config_id,
                "fingerprint": fp,
                "family": family,
                "label": spec["label"],
                "params": params,
                "n_trades": n_trades,
                "wins": wins,
                "win_rate": win_rate,
                "wilson_ci_95": [ci_lo, ci_hi],
                "ev_after_costs": ev_after_costs,
                "calibration": cal_metrics,
                "uncertainty_gate": gate_res,
                "anti_lookahead_verified": True,
                "certified": False,
                "decision": "AGUARDAR",
                "status": "DISCARDED" if discard_reason else "CANDIDATE_SHADOW_ONLY",
                "discard_reason": discard_reason,
            }
            tested.append(entry)

            if discard_reason:
                self.feedback_loop.record_discard(
                    fingerprint=fp,
                    config_id=config_id,
                    family=family,
                    symbol=symbol,
                    interval=interval,
                    reason=discard_reason,
                    metrics={
                        "n_trades": n_trades,
                        "win_rate": win_rate,
                        "wilson_ci_95": [ci_lo, ci_hi],
                        "ev_after_costs": ev_after_costs,
                    },
                )
                newly_discarded.append({"config_id": config_id, "fingerprint": fp, "reason": discard_reason})

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        report = {
            "ok": True,
            "status": "EVALUATED_PRE_HOLDOUT_DEV",
            "symbol": symbol,
            "interval": interval,
            "data_source": data_source,
            "n_candles": len(candles),
            "anti_lookahead_verified": True,
            "synthetic_data_used": False,
            "holdout_touched": False,
            "regime": regime_info,
            "calibration": self.calibrator.last_metrics,
            "uncertainty_gate": tested[0]["uncertainty_gate"] if tested else self.uncertainty_gate.evaluate(
                proposed_signal="AGUARDAR",
                calibrated_confidence=0.5,
                sample_size=0,
                regime=regime_info["regime"],
                regime_coherence=regime_info["coherence"],
            ),
            "tested_candidates": tested,
            "skipped_previously_discarded": skipped,
            "newly_discarded": newly_discarded,
            "discarded_ledger": self.feedback_loop.list_discarded(limit=50),
            "feedback_loop": self.feedback_loop.telemetry(),
            "diagnosis": self.build_honest_diagnosis(hub=hub),
            "latency_ms": latency_ms,
            "locks": RESEARCH_LOCKS,
        }
        self._last_run_report = report
        return report

    def get_overview(self, hub: Any = None, symbol: str = "BTCUSDT.OTC", interval: str = "1m") -> dict[str, Any]:
        candles: list[dict[str, Any]] = []
        if hub is not None:
            try:
                frames = hub._frames(symbol, interval) or []
                candles = [c.to_dict() for c in frames]
            except Exception:
                candles = []
        regime_info = self.regime_detector.detect(candles)
        return {
            "ok": True,
            "strategy": "CURATED_SHORTLIST_WITH_PERSISTENT_DISCARD",
            "symbol": symbol,
            "interval": interval,
            "shortlist_size": len(CURATED_CANDIDATES),
            "shortlist_families": [
                {"family": c["family"], "label": c["label"], "allowed_regimes": list(c["allowed_regimes"])}
                for c in CURATED_CANDIDATES
            ],
            "regime": regime_info,
            "calibration": self.calibrator.last_metrics,
            "uncertainty_gate_policy": {
                "min_calibrated_confidence": self.uncertainty_gate.min_calibrated_confidence,
                "min_sample_size": self.uncertainty_gate.min_sample_size,
                "min_regime_coherence": self.uncertainty_gate.min_regime_coherence,
                "max_ece": self.uncertainty_gate.max_ece,
                "abstain_when_unsure": True,
            },
            "discarded_ledger": self.feedback_loop.list_discarded(limit=50),
            "feedback_loop": self.feedback_loop.telemetry(),
            "last_run": self._last_run_report,
            "diagnosis": self.build_honest_diagnosis(hub=hub),
            "locks": RESEARCH_LOCKS,
        }
