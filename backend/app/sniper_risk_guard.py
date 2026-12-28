"""Camada anti-perda obrigatória e pré-entrada do modo SNIPER (sombra, R$ 0).

Estritamente separada do modo NORMAL: chamadas com mode != "SNIPER" não são avaliadas
por esta camada (NOT_APPLICABLE) e o modo NORMAL nunca é alterado por ela.

Todos os gates são obrigatórios; a meta de cadência (~24/dia) NUNCA fura nenhum gate.
Esta camada protege capital e limita sangria; ela não cria vantagem (EV).

Invariantes: DECISION=AGUARDAR, REAL_ORDERS=0, MARTINGALE=1.0x_HARD_BLOCKED,
KELLY=LOCKED_PENDING_VALIDATION, cost="R$ 0", SYNTHETIC_DATA=PROHIBITED.
"""

from __future__ import annotations

import math
import os
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GOVERNANCE: dict[str, Any] = {
    "mode_scope": "SNIPER_ONLY",
    "shadow_only": True,
    "DECISION": "AGUARDAR",
    "REAL_ORDERS": 0,
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "KELLY": "LOCKED_PENDING_VALIDATION",
    "cost": "R$ 0",
    "SYNTHETIC_DATA": "PROHIBITED",
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
}

Z95 = 1.959963984540054
STAKE_LADDER: tuple[float, ...] = (1.00, 0.50, 0.25, 0.00)
MAX_STAKE_MULTIPLIER = 1.0
DIRECTIONS = ("CALL", "PUT")


def wilson_lcb_95(hits: int, n: int, z: float = Z95) -> float | None:
    if n <= 0:
        return None
    p = hits / n
    denom = 1.0 + (z * z) / n
    center = p + (z * z) / (2.0 * n)
    margin = z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)
    return max(0.0, (center - margin) / denom)


def binary_ev(p: float, payout: float) -> float:
    """EV por unidade de stake de uma binária de payout fixo b: p*b - (1-p)."""
    return p * payout - (1.0 - p)


def binary_breakeven(payout: float) -> float:
    return 1.0 / (1.0 + payout)


def stake_multiplier_for_streak(consecutive_losses: int) -> float:
    """Escada anti-martingale estrita: 0 perdas -> 1.00x, 1 -> 0.50x, 2 -> 0.25x, >=3 -> 0.00x."""
    k = max(0, int(consecutive_losses))
    mult = STAKE_LADDER[k] if k < len(STAKE_LADDER) else 0.0
    if mult > MAX_STAKE_MULTIPLIER:  # pragma: no cover - defesa em profundidade
        raise AssertionError("MARTINGALE_HARD_BLOCK_VIOLATION")
    return float(mult)


def clamp_multiplier(mult: float) -> float:
    """Garante matematicamente 0 <= multiplicador <= 1.0 (MARTINGALE = 1.0x_HARD_BLOCKED)."""
    m = float(mult)
    if not math.isfinite(m):
        return 0.0
    return max(0.0, min(MAX_STAKE_MULTIPLIER, m))


def _utc_day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def _utc_hour(ms: int) -> int:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).hour


def normalize_direction(direction: str) -> str:
    d = str(direction or "").strip().upper()
    if d in ("CALL", "UP", "SHADOW_UP", "BUY"):
        return "CALL"
    if d in ("PUT", "DOWN", "SHADOW_DOWN", "SELL"):
        return "PUT"
    raise ValueError("DIRECTION_MUST_BE_CALL_OR_PUT")


@dataclass
class SniperRiskConfig:
    start_bankroll: float = 20.0
    base_stake: float = 1.0
    min_payout: float = 0.88
    min_p_lcb: float = 0.58
    max_daily_loss_pct: float = 0.03
    max_daily_loss_usd: float | None = None
    trailing_drawdown_pct: float = 0.10
    max_consecutive_losses: int = 2
    cooldown_ms: int = 30 * 60_000
    bucket_min_samples: int = 10
    daily_profit_target_pct: float | None = 0.10
    daily_profit_target_usd: float | None = None

    def __post_init__(self) -> None:
        if self.min_payout < 0.85:
            raise ValueError("MIN_PAYOUT_MUST_BE_AT_LEAST_0_85")
        if self.start_bankroll <= 0 or self.base_stake <= 0:
            raise ValueError("BANKROLL_AND_STAKE_MUST_BE_POSITIVE")
        if self.max_consecutive_losses < 1:
            raise ValueError("MAX_CONSECUTIVE_LOSSES_MUST_BE_POSITIVE")

    def daily_loss_cap_usd(self, day_start_bankroll: float) -> float:
        if self.max_daily_loss_usd is not None:
            return float(self.max_daily_loss_usd)
        return float(self.max_daily_loss_pct) * float(day_start_bankroll)

    def profit_target_usd(self, day_start_bankroll: float) -> float | None:
        if self.daily_profit_target_usd is not None:
            return float(self.daily_profit_target_usd)
        if self.daily_profit_target_pct is None:
            return None
        return float(self.daily_profit_target_pct) * float(day_start_bankroll)


@dataclass
class RiskDecision:
    allowed: bool
    stake_multiplier: float
    stake_usd: float
    reason_codes: list[str]
    snapshot: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sniper_risk_state (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  bankroll REAL NOT NULL,
  high_water_mark REAL NOT NULL,
  day_utc TEXT NOT NULL,
  day_start_bankroll REAL NOT NULL,
  consecutive_losses INTEGER NOT NULL DEFAULT 0,
  pause_until_ms INTEGER NOT NULL DEFAULT 0,
  trailing_tripped INTEGER NOT NULL DEFAULT 0,
  updated_at_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sniper_risk_buckets (
  symbol TEXT NOT NULL,
  interval TEXT NOT NULL,
  direction TEXT NOT NULL,
  hour_utc INTEGER NOT NULL,
  n INTEGER NOT NULL DEFAULT 0,
  wins INTEGER NOT NULL DEFAULT 0,
  losses INTEGER NOT NULL DEFAULT 0,
  ties INTEGER NOT NULL DEFAULT 0,
  pnl_usd REAL NOT NULL DEFAULT 0,
  updated_at_ms INTEGER NOT NULL,
  PRIMARY KEY (symbol, interval, direction, hour_utc)
);
CREATE TABLE IF NOT EXISTS sniper_risk_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts_ms INTEGER NOT NULL,
  kind TEXT NOT NULL,
  symbol TEXT,
  interval TEXT,
  direction TEXT,
  allowed INTEGER,
  stake_multiplier REAL,
  pnl_usd REAL,
  reason_codes TEXT NOT NULL,
  bankroll_after REAL
);
"""


def resolve_sniper_risk_db_path(data_dir: str | Path | None = None) -> Path:
    override = os.environ.get("TITAN_SNIPER_RISK_DB", "").strip()
    if override:
        return Path(override)
    data = Path("/data")
    if data.is_dir() and os.access(data, os.W_OK):
        return data / "sniper_risk_guard.db"
    base = Path(data_dir) if data_dir is not None else Path(os.environ.get("TITAN_DATA_DIR", "/tmp"))
    return base / "sniper_risk_guard.db"


class SniperRiskGuard:
    """Gate pré-entrada obrigatório do SNIPER, persistido em SQLite próprio (isolado)."""

    def __init__(self, db_path: str | Path, config: SniperRiskConfig | None = None) -> None:
        self.config = config or SniperRiskConfig()
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            now = int(time.time() * 1000)
            self._conn.execute(
                "INSERT OR IGNORE INTO sniper_risk_state (id, bankroll, high_water_mark, day_utc, day_start_bankroll, updated_at_ms) "
                "VALUES (1, ?, ?, ?, ?, ?)",
                (self.config.start_bankroll, self.config.start_bankroll, _utc_day(now), self.config.start_bankroll, now),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ state
    def _state(self, now_ms: int) -> dict[str, Any]:
        row = dict(self._conn.execute("SELECT * FROM sniper_risk_state WHERE id = 1").fetchone())
        day = _utc_day(now_ms)
        if row["day_utc"] != day:
            # Novo dia UTC: reinicia perda diária/stop-win; trailing e sequência persistem.
            row["day_utc"] = day
            row["day_start_bankroll"] = row["bankroll"]
            self._conn.execute(
                "UPDATE sniper_risk_state SET day_utc=?, day_start_bankroll=?, updated_at_ms=? WHERE id=1",
                (day, row["bankroll"], now_ms),
            )
            self._conn.commit()
        if row["pause_until_ms"] and now_ms >= row["pause_until_ms"]:
            # Cooldown cumprido: religa no máximo na stake base (escada reinicia em 1.00x).
            row["pause_until_ms"] = 0
            row["consecutive_losses"] = 0
            self._conn.execute(
                "UPDATE sniper_risk_state SET pause_until_ms=0, consecutive_losses=0, updated_at_ms=? WHERE id=1",
                (now_ms,),
            )
            self._conn.commit()
        return row

    def bucket_stats(self, symbol: str, interval: str, direction: str, hour_utc: int, payout: float | None) -> dict[str, Any]:
        d = normalize_direction(direction)
        row = self._conn.execute(
            "SELECT * FROM sniper_risk_buckets WHERE symbol=? AND interval=? AND direction=? AND hour_utc=?",
            (symbol, interval, d, int(hour_utc)),
        ).fetchone()
        n = int(row["n"]) if row else 0
        wins = int(row["wins"]) if row else 0
        losses = int(row["losses"]) if row else 0
        ties = int(row["ties"]) if row else 0
        decided = wins + losses
        hit_rate = (wins / decided) if decided > 0 else None
        lcb = wilson_lcb_95(wins, decided) if decided > 0 else None
        b = payout if payout is not None else self.config.min_payout
        ev_lcb = binary_ev(lcb, b) if lcb is not None else None
        be = binary_breakeven(b)
        if n < self.config.bucket_min_samples:
            status = "INSUFFICIENT_SAMPLE"
            veto = False
        elif (ev_lcb is not None and ev_lcb < 0.0) or (hit_rate is not None and hit_rate < be):
            status = "VETO"
            veto = True
        else:
            status = "OK"
            veto = False
        return {
            "symbol": symbol, "interval": interval, "direction": d, "hour_utc": int(hour_utc),
            "n": n, "wins": wins, "losses": losses, "ties": ties,
            "hit_rate": None if hit_rate is None else round(hit_rate, 6),
            "wilson_lcb_95": None if lcb is None else round(lcb, 6),
            "payout_ref": b, "breakeven": round(be, 6),
            "ev_lcb_95": None if ev_lcb is None else round(ev_lcb, 6),
            "status": status, "veto": veto,
        }

    # --------------------------------------------------------------- evaluate
    def evaluate_entry(
        self,
        *,
        symbol: str,
        interval: str,
        direction: str,
        payout: float | None,
        p_lcb: float | None,
        now_ms: int | None = None,
        mode: str = "SNIPER",
        confluence_ok: bool | None = None,
    ) -> RiskDecision:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        if str(mode).upper() != "SNIPER":
            return RiskDecision(False, 0.0, 0.0, ["NOT_APPLICABLE_NORMAL_MODE_UNAFFECTED"], {**GOVERNANCE, "mode": mode})
        cfg = self.config
        reasons: list[str] = []
        with self._lock:
            st = self._state(now)
            d = normalize_direction(direction)
            hour = _utc_hour(now)
            bankroll = float(st["bankroll"])
            day_start = float(st["day_start_bankroll"])
            hwm = float(st["high_water_mark"])
            daily_pnl = bankroll - day_start
            streak = int(st["consecutive_losses"])

            # 1. Payout dinâmico + EV
            if payout is None or not math.isfinite(float(payout)):
                reasons.append("PAYOUT_UNAVAILABLE")
            elif float(payout) < cfg.min_payout:
                reasons.append("PAYOUT_BELOW_MIN")
            if p_lcb is None or not math.isfinite(float(p_lcb)):
                reasons.append("P_LCB_UNAVAILABLE")
            else:
                if float(p_lcb) < cfg.min_p_lcb:
                    reasons.append(f"P_LCB_BELOW_TARGET_{d}")
                if payout is not None and math.isfinite(float(payout)):
                    if binary_ev(float(p_lcb), float(payout)) <= 0.0:
                        reasons.append(f"EV_LCB_NOT_POSITIVE_{d}")

            # Confluência (quando informada pelo chamador SNIPER)
            if confluence_ok is False:
                reasons.append("CONFLUENCE_INCOMPLETE")

            # 2. Perda máxima diária
            loss_cap = cfg.daily_loss_cap_usd(day_start)
            if daily_pnl <= -loss_cap + 1e-12:
                reasons.append("DAILY_MAX_LOSS_BREAKER")

            # 3. Drawdown trailing (travado até revisão explícita)
            dd = (hwm - bankroll) / hwm if hwm > 0 else 0.0
            trailing = bool(st["trailing_tripped"]) or dd >= cfg.trailing_drawdown_pct - 1e-12
            if trailing and not st["trailing_tripped"]:
                self._conn.execute("UPDATE sniper_risk_state SET trailing_tripped=1 WHERE id=1")
                self._conn.commit()
            if trailing:
                reasons.append("TRAILING_DRAWDOWN_BREAKER")

            # 4. Corte por sequência de perdas
            if st["pause_until_ms"] and now < st["pause_until_ms"]:
                reasons.append("LOSS_STREAK_COOLDOWN")
            elif streak >= cfg.max_consecutive_losses:
                reasons.append("LOSS_STREAK_COOLDOWN")

            # 5. Veto de bucket (symbol, interval, direction, hour_utc)
            bucket = self.bucket_stats(symbol, interval, d, hour, payout if payout is not None else None)
            if bucket["veto"]:
                reasons.append("NEGATIVE_EXPECTANCY_BUCKET_VETO")

            # 6. Escada anti-martingale
            mult = clamp_multiplier(stake_multiplier_for_streak(streak))
            if mult <= 0.0:
                reasons.append("DELEVERAGE_STAKE_ZERO")

            # 7. Stop-win diário
            target = cfg.profit_target_usd(day_start)
            if target is not None and daily_pnl >= target - 1e-12:
                reasons.append("DAILY_STOP_WIN_LOCK")

            allowed = not reasons
            if not allowed:
                mult_out = 0.0 if any(r in reasons for r in (
                    "DAILY_MAX_LOSS_BREAKER", "TRAILING_DRAWDOWN_BREAKER", "LOSS_STREAK_COOLDOWN",
                    "DELEVERAGE_STAKE_ZERO", "DAILY_STOP_WIN_LOCK")) else mult
            else:
                mult_out = mult
            mult_out = clamp_multiplier(mult_out)
            stake = round(cfg.base_stake * mult_out, 6) if allowed else 0.0
            if allowed and stake > bankroll:
                allowed = False
                reasons.append("INSUFFICIENT_SIM_BANKROLL")
                stake = 0.0
            snapshot = {
                **GOVERNANCE,
                "mode": "SNIPER",
                "symbol": symbol, "interval": interval, "direction": d, "hour_utc": hour,
                "payout": payout, "p_lcb": p_lcb,
                "ev_lcb_95": None if (p_lcb is None or payout is None) else round(binary_ev(float(p_lcb), float(payout)), 6),
                "min_payout": cfg.min_payout, "min_p_lcb": cfg.min_p_lcb,
                "sim_bankroll": round(bankroll, 6),
                "day_utc": st["day_utc"], "day_start_bankroll": round(day_start, 6),
                "daily_pnl": round(daily_pnl, 6), "daily_loss_cap_usd": round(loss_cap, 6),
                "daily_profit_target_usd": None if target is None else round(target, 6),
                "high_water_mark": round(hwm, 6), "trailing_drawdown_pct": round(dd, 6),
                "trailing_limit_pct": cfg.trailing_drawdown_pct, "trailing_tripped": trailing,
                "consecutive_losses": streak, "max_consecutive_losses": cfg.max_consecutive_losses,
                "pause_until_ms": int(st["pause_until_ms"]),
                "ladder_multiplier": mult, "bucket": bucket,
                "cadence_target_daily": 24,
                "cadence_note": "A meta de ~24/dia é métrica de frequência e nunca fura nenhum gate.",
            }
            codes = reasons if reasons else ["ALL_GATES_PASSED"]
            self._conn.execute(
                "INSERT INTO sniper_risk_events (ts_ms, kind, symbol, interval, direction, allowed, stake_multiplier, reason_codes, bankroll_after) "
                "VALUES (?, 'EVALUATE', ?, ?, ?, ?, ?, ?, ?)",
                (now, symbol, interval, d, int(allowed), mult_out, ",".join(codes), bankroll),
            )
            self._conn.commit()
            return RiskDecision(allowed, mult_out, stake, codes, snapshot)

    # ---------------------------------------------------------------- outcome
    def record_outcome(
        self,
        *,
        symbol: str,
        interval: str,
        direction: str,
        outcome: str,
        stake_usd: float,
        payout: float,
        entry_ms: int,
        settled_ms: int | None = None,
    ) -> dict[str, Any]:
        """Registra resultado de uma entrada SNIPER simulada já liberada pelo guard."""
        d = normalize_direction(direction)
        o = str(outcome).strip().upper()
        if o not in ("WIN", "LOSS", "TIE"):
            raise ValueError("OUTCOME_MUST_BE_WIN_LOSS_OR_TIE")
        stake = float(stake_usd)
        if stake < 0 or stake > self.config.base_stake + 1e-12:
            raise ValueError("STAKE_OUT_OF_BOUNDS_MARTINGALE_BLOCKED")
        now = int(settled_ms if settled_ms is not None else time.time() * 1000)
        if o == "WIN":
            pnl = stake * float(payout)
        elif o == "LOSS":
            pnl = -stake
        else:
            pnl = 0.0
        with self._lock:
            st = self._state(now)
            bankroll = float(st["bankroll"]) + pnl
            hwm = max(float(st["high_water_mark"]), bankroll)
            streak = int(st["consecutive_losses"])
            pause_until = int(st["pause_until_ms"])
            if o == "LOSS":
                streak += 1
                if streak >= self.config.max_consecutive_losses:
                    pause_until = now + int(self.config.cooldown_ms)
            elif o == "WIN":
                streak = 0
            dd = (hwm - bankroll) / hwm if hwm > 0 else 0.0
            trailing = int(bool(st["trailing_tripped"]) or dd >= self.config.trailing_drawdown_pct - 1e-12)
            self._conn.execute(
                "UPDATE sniper_risk_state SET bankroll=?, high_water_mark=?, consecutive_losses=?, pause_until_ms=?, trailing_tripped=?, updated_at_ms=? WHERE id=1",
                (bankroll, hwm, streak, pause_until, trailing, now),
            )
            hour = _utc_hour(int(entry_ms))
            self._conn.execute(
                "INSERT INTO sniper_risk_buckets (symbol, interval, direction, hour_utc, n, wins, losses, ties, pnl_usd, updated_at_ms) "
                "VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?) "
                "ON CONFLICT(symbol, interval, direction, hour_utc) DO UPDATE SET n=n+1, wins=wins+excluded.wins, "
                "losses=losses+excluded.losses, ties=ties+excluded.ties, pnl_usd=pnl_usd+excluded.pnl_usd, updated_at_ms=excluded.updated_at_ms",
                (symbol, interval, d, hour, int(o == "WIN"), int(o == "LOSS"), int(o == "TIE"), pnl, now),
            )
            self._conn.execute(
                "INSERT INTO sniper_risk_events (ts_ms, kind, symbol, interval, direction, pnl_usd, reason_codes, bankroll_after) VALUES (?, 'OUTCOME', ?, ?, ?, ?, ?, ?)",
                (now, symbol, interval, d, pnl, o, bankroll),
            )
            self._conn.commit()
            return {"outcome": o, "pnl_usd": round(pnl, 6), "bankroll": round(bankroll, 6), "consecutive_losses": streak,
                    "pause_until_ms": pause_until, "trailing_tripped": bool(trailing), **GOVERNANCE}

    def review_reset_trailing(self, now_ms: int | None = None) -> dict[str, Any]:
        """Revisão explícita (humana) do trailing breaker; nunca automática."""
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        with self._lock:
            st = self._state(now)
            self._conn.execute(
                "UPDATE sniper_risk_state SET trailing_tripped=0, high_water_mark=?, updated_at_ms=? WHERE id=1",
                (st["bankroll"], now),
            )
            self._conn.commit()
        return {"trailing_tripped": False}

    # ----------------------------------------------------------------- status
    def status(self, now_ms: int | None = None) -> dict[str, Any]:
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        with self._lock:
            st = self._state(now)
            cfg = self.config
            bankroll = float(st["bankroll"])
            day_start = float(st["day_start_bankroll"])
            hwm = float(st["high_water_mark"])
            daily_pnl = bankroll - day_start
            streak = int(st["consecutive_losses"])
            buckets = []
            vetoed = []
            for r in self._conn.execute("SELECT * FROM sniper_risk_buckets ORDER BY symbol, interval, direction, hour_utc").fetchall():
                b = self.bucket_stats(r["symbol"], r["interval"], r["direction"], r["hour_utc"], None)
                buckets.append(b)
                if b["veto"]:
                    vetoed.append(b)
            counts = {r["reason_codes"]: r["c"] for r in self._conn.execute(
                "SELECT reason_codes, COUNT(*) AS c FROM sniper_risk_events WHERE kind='EVALUATE' AND allowed=0 GROUP BY reason_codes")}
            evals = self._conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(allowed),0) AS a FROM sniper_risk_events WHERE kind='EVALUATE'").fetchone()
            outcomes = self._conn.execute("SELECT COUNT(*) AS n FROM sniper_risk_events WHERE kind='OUTCOME'").fetchone()
            paused = bool(st["pause_until_ms"] and now < st["pause_until_ms"]) or streak >= cfg.max_consecutive_losses
            target = cfg.profit_target_usd(day_start)
            loss_cap = cfg.daily_loss_cap_usd(day_start)
            mult = clamp_multiplier(stake_multiplier_for_streak(streak))
            return {
                **GOVERNANCE,
                "guard": "SNIPER_ANTI_LOSS_PRE_ENTRY_LAYER",
                "read_only": True,
                "config": asdict(cfg),
                "simulation": {
                    "start_bankroll": cfg.start_bankroll,
                    "bankroll": round(bankroll, 6),
                    "high_water_mark": round(hwm, 6),
                    "day_utc": st["day_utc"],
                    "day_start_bankroll": round(day_start, 6),
                    "daily_pnl": round(daily_pnl, 6),
                    "outcomes_recorded": int(outcomes["n"]),
                },
                "circuit_breakers": {
                    "daily_max_loss": {"cap_usd": round(loss_cap, 6), "tripped": daily_pnl <= -loss_cap + 1e-12},
                    "trailing_drawdown": {
                        "limit_pct": cfg.trailing_drawdown_pct,
                        "current_drawdown_pct": round((hwm - bankroll) / hwm, 6) if hwm > 0 else 0.0,
                        "tripped": bool(st["trailing_tripped"]),
                        "reset": "EXPLICIT_REVIEW_ONLY",
                    },
                    "loss_streak": {
                        "consecutive_losses": streak,
                        "max_consecutive_losses": cfg.max_consecutive_losses,
                        "paused": paused,
                        "pause_until_ms": int(st["pause_until_ms"]),
                    },
                    "daily_stop_win": {
                        "target_usd": None if target is None else round(target, 6),
                        "locked": target is not None and daily_pnl >= target - 1e-12,
                        "note": "Protege o lucro do dia contra devolução; não cria EV.",
                    },
                },
                "deleveraging": {
                    "ladder": list(STAKE_LADDER),
                    "current_multiplier": mult,
                    "max_multiplier": MAX_STAKE_MULTIPLIER,
                    "base_stake_usd": cfg.base_stake,
                },
                "buckets": buckets,
                "vetoed_buckets": vetoed,
                "evaluations": {"total": int(evals["n"]), "allowed": int(evals["a"]), "blocked_by_reasons": counts},
                "gates_mandatory": [
                    "PAYOUT_AND_EV_LCB", "DAILY_MAX_LOSS", "TRAILING_DRAWDOWN", "LOSS_STREAK",
                    "NEGATIVE_EXPECTANCY_BUCKET", "ANTI_MARTINGALE_LADDER", "DAILY_STOP_WIN",
                ],
                "cadence_note": "A meta de ~24 operações/dia nunca fura nenhum gate.",
                "honesty_note": "A camada limita sangria e devolução; não transforma EV negativo em positivo.",
            }


_GUARD: SniperRiskGuard | None = None
_GUARD_LOCK = threading.Lock()


def get_default_guard() -> SniperRiskGuard:
    global _GUARD
    with _GUARD_LOCK:
        if _GUARD is None:
            _GUARD = SniperRiskGuard(resolve_sniper_risk_db_path())
        return _GUARD
