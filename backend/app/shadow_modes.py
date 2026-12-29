"""Três modos sombra lado a lado + placar diário (00:00 America/Sao_Paulo) + lucro simulado 1.0x.

Modos (todos estritamente sombra / somente leitura de resultados já liquidados):
  * mode_1m_fast                 -> chart_exhaustion_shadow_signals, interval='1m', sem trava (unfiltered)
  * mode_1m_selective_champion   -> chart_exhaustion_shadow_signals, interval='1m',
                                    htf_trend_aligned=1 AND anti_loss_allowed=1 (inclui VETO_HIGH_OPEN_GAP_GT_2BP)
  * mode_classic_5m_15m          -> shadow_predictions 5m/15m + chart_exhaustion_shadow_signals 15m

O placar diário é uma JANELA por timestamp >= 00:00 America/Sao_Paulo (UTC-3). Nada é apagado:
o histórico completo continua em ``all_time``.

Lucro simulado sempre com stake fixo 1.0x (US$ 1.00): vitória = +payout/100, derrota = -1.0.
Payout: observado ao vivo pela ponte X Global quando houver; senão referência 85% (REFERENCE_85_PCT).

REAL_ORDERS=0 | DECISION=AGUARDAR | MARTINGALE=1.0x_HARD_BLOCKED | custo R$ 0 | zero dado sintético.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

BRT = ZoneInfo("America/Sao_Paulo")
DAILY_RESET_TIMEZONE = "America/Sao_Paulo"
REFERENCE_PAYOUT_PCT = 85.0
STAKE_USD_1X = 1.0

MODE_1M_FAST = "mode_1m_fast"
MODE_1M_SELECTIVE = "mode_1m_selective_champion"
MODE_CLASSIC = "mode_classic_5m_15m"
SHADOW_MODES: tuple[str, ...] = (MODE_1M_FAST, MODE_1M_SELECTIVE, MODE_CLASSIC)
DEFAULT_SHADOW_MODE = MODE_1M_SELECTIVE
SELECTION_STATE_KEY = "selected_shadow_mode"
SHADOW_SYSTEM_VERSION = "v2.0-dual-consensus-1m"
EPOCH_MS_STATE_KEY = "shadow_scoreboard_epoch_ms"
EPOCH_VERSION_STATE_KEY = "shadow_scoreboard_epoch_version"

MODE_LABELS = {
    MODE_1M_FAST: "1 minuto rápido (sem trava)",
    MODE_1M_SELECTIVE: "1 minuto seletivo campeão (Dual-Consensus c2c/o2c + HTF + Anti-Loss)",
    MODE_CLASSIC: "Clássico 5m/15m (modo antigo com AGUARDAR)",
}

GUARDRAILS = {
    "decision": "AGUARDAR",
    "DECISION": "AGUARDAR",
    "real_orders": 0,
    "REAL_ORDERS": 0,
    "martingale": "1.0x_HARD_BLOCKED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "stake_usd": STAKE_USD_1X,
    "cost": "R$ 0",
    "shadow_only": True,
}

_MEMORY_SELECTION: dict[str, str] = {}
_MEMORY_EPOCH: dict[str, tuple[int, str]] = {}
_MEMORY_LOCK = threading.Lock()


class InvalidShadowMode(ValueError):
    pass


def daily_window_start_ms(now_ms: int | None = None) -> int:
    """Epoch ms de 00:00 America/Sao_Paulo do dia corrente (em BRT)."""
    now = datetime.fromtimestamp(
        (now_ms if now_ms is not None else int(time.time() * 1000)) / 1000.0, tz=BRT
    )
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp() * 1000)


def _connect_ro(path: str | Path | None) -> sqlite3.Connection | None:
    if path is None:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error:
        return None


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        is not None
    )


def _columns(conn: sqlite3.Connection, name: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({name})").fetchall()}


def normalize_payouts(payouts: dict[str, Any] | None) -> dict[str, float]:
    """Aceita {symbol: pct} ou {symbol: {\"live_observed_payout_pct\": pct}}."""
    out: dict[str, float] = {}
    for sym, rec in (payouts or {}).items():
        val = rec.get("live_observed_payout_pct") if isinstance(rec, dict) else rec
        try:
            if val is not None:
                out[str(sym).upper()] = float(val)
        except (TypeError, ValueError):
            continue
    return out


def payout_for(symbol: str, payouts: dict[str, float]) -> tuple[float, str]:
    key = str(symbol or "").upper()
    if key in payouts:
        return payouts[key], "BRIDGE_OBSERVED"
    base = key[:-4] if key.endswith(".OTC") else key
    for cand in (base, base + ".OTC"):
        if cand in payouts:
            return payouts[cand], "BRIDGE_OBSERVED"
    return REFERENCE_PAYOUT_PCT, "REFERENCE_85_PCT"


def _load_mode_rows(conn: sqlite3.Connection | None) -> dict[str, list[tuple[str, int, int]]]:
    """Por modo: lista de (symbol, settled_ts_ms, hit 0/1) de resultados liquidados reais."""
    rows: dict[str, list[tuple[str, int, int]]] = {m: [] for m in SHADOW_MODES}
    if conn is None:
        return rows
    if _table_exists(conn, "chart_exhaustion_shadow_signals"):
        cols = _columns(conn, "chart_exhaustion_shadow_signals")
        al = "anti_loss_allowed" if "anti_loss_allowed" in cols else "1"
        htf = "htf_trend_aligned" if "htf_trend_aligned" in cols else "0"
        dc_al = "dual_consensus_aligned" if "dual_consensus_aligned" in cols else "0"
        dc_hit = "dual_consensus_hit_c2c" if "dual_consensus_hit_c2c" in cols else "NULL"
        for r in conn.execute(
            f"""SELECT symbol, interval, direction, settled_at_ms, hit_close_to_close,
                       COALESCE({al}, 1) AS al, COALESCE({htf}, 0) AS htf,
                       COALESCE({dc_al}, 0) AS dc_al, {dc_hit} AS dc_hit
                FROM chart_exhaustion_shadow_signals
                WHERE settled_at_ms IS NOT NULL
                  AND (
                        (hit_close_to_close IS NOT NULL AND direction IN ('CALL', 'PUT'))
                     OR (COALESCE({dc_al}, 0) = 1 AND {dc_hit} IS NOT NULL)
                  )"""
        ).fetchall():
            iv = str(r["interval"])
            has_legacy = str(r["direction"]) in ("CALL", "PUT") and r["hit_close_to_close"] is not None
            has_dc = int(r["dc_al"]) == 1 and r["dc_hit"] is not None
            if iv == "1m":
                if has_legacy:
                    legacy_item = (
                        str(r["symbol"]),
                        int(r["settled_at_ms"]),
                        1 if int(r["hit_close_to_close"]) == 1 else 0,
                    )
                    rows[MODE_1M_FAST].append(legacy_item)
                if has_dc:
                    rows[MODE_1M_SELECTIVE].append(
                        (
                            str(r["symbol"]),
                            int(r["settled_at_ms"]),
                            1 if int(r["dc_hit"]) == 1 else 0,
                        )
                    )
                elif has_legacy and int(r["al"]) == 1 and int(r["htf"]) == 1:
                    rows[MODE_1M_SELECTIVE].append(legacy_item)
            elif iv == "15m" and has_legacy:
                rows[MODE_CLASSIC].append(
                    (
                        str(r["symbol"]),
                        int(r["settled_at_ms"]),
                        1 if int(r["hit_close_to_close"]) == 1 else 0,
                    )
                )
    if _table_exists(conn, "shadow_predictions"):
        for r in conn.execute(
            """SELECT symbol, scored_at_ms, hit
               FROM shadow_predictions
               WHERE scored_at_ms IS NOT NULL
                 AND hit IS NOT NULL
                 AND prediction IN ('SHADOW_UP', 'SHADOW_DOWN')
                 AND interval IN ('5m', '15m')"""
        ).fetchall():
            rows[MODE_CLASSIC].append(
                (str(r["symbol"]), int(r["scored_at_ms"]), 1 if int(r["hit"]) == 1 else 0)
            )
    return rows


def summarize(items: Iterable[tuple[str, int, int]], payouts: dict[str, float]) -> dict[str, Any]:
    n = wins = 0
    profit = 0.0
    sources: set[str] = set()
    for sym, _ts, hit in items:
        pct, src = payout_for(sym, payouts)
        sources.add(src)
        n += 1
        if hit:
            wins += 1
            profit += STAKE_USD_1X * pct / 100.0
        else:
            profit -= STAKE_USD_1X
    losses = n - wins
    if not sources or sources == {"REFERENCE_85_PCT"}:
        payout_source = "REFERENCE_85_PCT"
    elif sources == {"BRIDGE_OBSERVED"}:
        payout_source = "BRIDGE_OBSERVED"
    else:
        payout_source = "MIXED_BRIDGE_OBSERVED_AND_REFERENCE_85_PCT"
    return {
        "n": n,
        "wins": wins,
        "losses": losses,
        "hit_rate": round(wins / n, 6) if n else None,
        "simulated_profit_usd_1x": round(profit, 6),
        "roi_pct_1x": round(profit / (n * STAKE_USD_1X) * 100.0, 4) if n else None,
        "stake_usd": STAKE_USD_1X,
        "payout_source": payout_source,
    }


DISCARD_REASON_NEGATIVE = "NEGATIVE_SIMULATED_PROFIT"
MIN_CHAMPION_ACCURACY = 0.59
BELOW_59_PCT_FLOOR = "BELOW_59_PCT_FLOOR"
DISCARDED_SELECT_DETAIL = "Modo descartado por prejuízo simulado negativo"
DAILY_DISCARD_MIN_N = 5


class DiscardedShadowMode(InvalidShadowMode):
    """Modo válido, porém descartado da seleção por lucro simulado negativo."""


def mode_discard_state(daily: dict[str, Any], all_time: dict[str, Any]) -> tuple[bool, str, str | None]:
    """Retorna (selectable, status, discard_reason) de um modo.

    Descartado se lucro simulado histórico < 0 (com amostra) ou lucro diário < 0 com >= 5 entradas hoje.
    """
    all_n = int(all_time.get("n") or 0)
    daily_n = int(daily.get("n") or 0)
    all_neg = all_n > 0 and float(all_time.get("simulated_profit_usd_1x") or 0.0) < 0.0
    daily_neg = daily_n >= DAILY_DISCARD_MIN_N and float(daily.get("simulated_profit_usd_1x") or 0.0) < 0.0
    if all_neg or daily_neg:
        return False, "DISCARDED_NEGATIVE_PROFIT", DISCARD_REASON_NEGATIVE
    if all_n == 0:
        return True, "AWAITING_SAMPLE", None
    hr = all_time.get("hit_rate")
    if hr is None and all_n > 0:
        hr = int(all_time.get("wins") or 0) / all_n
    if hr is not None and float(hr) + 1e-12 < MIN_CHAMPION_ACCURACY:
        return False, "DISCARDED_BELOW_59_PCT_FLOOR", BELOW_59_PCT_FLOOR
    return True, "ACTIVE_PROFITABLE", None


def _leader(
    modes: dict[str, dict[str, Any]],
    window: str,
    key: str,
    *,
    require_non_negative_profit: bool = False,
) -> str | None:
    best: str | None = None
    best_val: float | None = None
    for m in SHADOW_MODES:
        if modes[m].get("selectable") is False:
            continue  # nunca recomendar modo descartado por prejuízo
        w = modes[m][window]
        if int(w["n"]) < 1:
            continue
        if require_non_negative_profit and float(w.get("simulated_profit_usd_1x") or 0.0) < 0.0:
            continue
        val = w.get(key)
        if val is None:
            continue
        if best_val is None or float(val) > best_val + 1e-12:
            best, best_val = m, float(val)
    return best


def _mem_key(path: str | Path | None) -> str:
    return str(Path(path).resolve()) if path is not None else "__none__"


def get_selected_shadow_mode(shadow_db_path: str | Path | None) -> str:
    conn = _connect_ro(shadow_db_path)
    if conn is not None:
        try:
            if _table_exists(conn, "shadow_state"):
                row = conn.execute(
                    "SELECT value FROM shadow_state WHERE key=?", (SELECTION_STATE_KEY,)
                ).fetchone()
                if row is not None and str(row[0]) in SHADOW_MODES:
                    return str(row[0])
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    with _MEMORY_LOCK:
        return _MEMORY_SELECTION.get(_mem_key(shadow_db_path), DEFAULT_SHADOW_MODE)


def current_mode_states(
    shadow_db_path: str | Path | None,
    *,
    payouts: dict[str, Any] | None = None,
    now_ms: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Estado atual (daily/all_time + selectable) de cada modo, lido do DB."""
    return build_shadow_modes_report(shadow_db_path, payouts=payouts, now_ms=now_ms)["modes"]


def set_selected_shadow_mode(
    shadow_db_path: str | Path | None,
    mode: Any,
    *,
    payouts: dict[str, Any] | None = None,
    now_ms: int | None = None,
) -> str:
    if isinstance(mode, str) and mode in SHADOW_MODES:
        state = current_mode_states(shadow_db_path, payouts=payouts, now_ms=now_ms).get(mode) or {}
        if state.get("selectable") is False:
            raise DiscardedShadowMode(DISCARDED_SELECT_DETAIL)
    if not isinstance(mode, str) or mode not in SHADOW_MODES:
        raise InvalidShadowMode(f"modo inválido; permitidos: {', '.join(SHADOW_MODES)}")
    persisted = False
    if shadow_db_path is not None and Path(shadow_db_path).is_file():
        try:
            conn = sqlite3.connect(str(shadow_db_path), timeout=3.0)
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS shadow_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
                )
                conn.execute(
                    "INSERT INTO shadow_state (key, value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (SELECTION_STATE_KEY, mode),
                )
                conn.commit()
                persisted = True
            finally:
                conn.close()
        except sqlite3.Error:
            persisted = False
    if not persisted:
        with _MEMORY_LOCK:
            _MEMORY_SELECTION[_mem_key(shadow_db_path)] = mode
    return mode


def get_shadow_scoreboard_epoch(
    shadow_db_path: str | Path | None,
) -> tuple[int | None, str | None]:
    """Retorna (epoch_ms, version) do ciclo limpo atual do placar, sem apagar histórico."""
    conn = _connect_ro(shadow_db_path)
    if conn is not None:
        try:
            if _table_exists(conn, "shadow_state"):
                r_ms = conn.execute(
                    "SELECT value FROM shadow_state WHERE key=?", (EPOCH_MS_STATE_KEY,)
                ).fetchone()
                r_ver = conn.execute(
                    "SELECT value FROM shadow_state WHERE key=?", (EPOCH_VERSION_STATE_KEY,)
                ).fetchone()
                if r_ms is not None:
                    try:
                        return int(str(r_ms[0])), (str(r_ver[0]) if r_ver is not None else None)
                    except ValueError:
                        pass
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    with _MEMORY_LOCK:
        mem = _MEMORY_EPOCH.get(_mem_key(shadow_db_path))
    if mem is not None:
        return mem
    return None, None


def reset_shadow_scoreboard_epoch(
    shadow_db_path: str | Path | None,
    *,
    epoch_ms: int | None = None,
    system_version: str = SHADOW_SYSTEM_VERSION,
) -> tuple[int, str]:
    """Inicia um novo ciclo limpo do placar exibido a partir de epoch_ms (histórico 100% preservado)."""
    ts_ms = int(epoch_ms if epoch_ms is not None else time.time() * 1000)
    ver = str(system_version or SHADOW_SYSTEM_VERSION)
    persisted = False
    if shadow_db_path is not None and Path(shadow_db_path).is_file():
        try:
            conn = sqlite3.connect(str(shadow_db_path), timeout=3.0)
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS shadow_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
                )
                conn.execute(
                    "INSERT INTO shadow_state (key, value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (EPOCH_MS_STATE_KEY, str(ts_ms)),
                )
                conn.execute(
                    "INSERT INTO shadow_state (key, value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (EPOCH_VERSION_STATE_KEY, ver),
                )
                conn.commit()
                persisted = True
            finally:
                conn.close()
        except sqlite3.Error:
            persisted = False
    if not persisted:
        with _MEMORY_LOCK:
            _MEMORY_EPOCH[_mem_key(shadow_db_path)] = (ts_ms, ver)
    return ts_ms, ver



def _read_online_loss_learner_summary(
    shadow_db_path: str | Path | None,
    *,
    epoch_ms: int | None,
) -> dict[str, Any]:
    conn = _connect_ro(shadow_db_path)
    if conn is None:
        return {
            "enabled": True,
            "losses_analyzed_total": 0,
            "losses_analyzed_epoch": 0,
            "total_closed_learned": 0,
            "vetoes_triggered": 0,
            "active_veto_patterns_count": 0,
            "top_active_avoidance_patterns": [],
        }
    try:
        if not _table_exists(conn, "shadow_loss_autopsy"):
            return {
                "enabled": True,
                "losses_analyzed_total": 0,
                "losses_analyzed_epoch": 0,
                "total_closed_learned": 0,
                "vetoes_triggered": 0,
                "active_veto_patterns_count": 0,
                "top_active_avoidance_patterns": [],
            }
        total = int(conn.execute("SELECT COUNT(*) FROM shadow_loss_autopsy").fetchone()[0])
        if epoch_ms is not None:
            ep = int(
                conn.execute(
                    "SELECT COUNT(*) FROM shadow_loss_autopsy WHERE settled_at_ms >= ?",
                    (int(epoch_ms),),
                ).fetchone()[0]
            )
        else:
            ep = total
        wrow = (
            conn.execute(
                "SELECT losses_learned, wins_learned, vetoes_triggered FROM shadow_loss_learner_weights LIMIT 1"
            ).fetchone()
            if _table_exists(conn, "shadow_loss_learner_weights")
            else None
        )
        learned = (int(wrow[0]) + int(wrow[1])) if wrow is not None else 0
        vetoes = int(wrow[2]) if wrow is not None else 0
        active_vetos = 0
        top_pats: list[dict[str, Any]] = []
        if _table_exists(conn, "shadow_loss_pattern_stats"):
            active_vetos = int(
                conn.execute("SELECT COUNT(*) FROM shadow_loss_pattern_stats WHERE active_veto = 1").fetchone()[0]
            )
            for r in conn.execute(
                """SELECT pattern_key, posterior_wr, n_eff, total_losses, total_wins, active_veto
                   FROM shadow_loss_pattern_stats
                   WHERE total_losses > 0
                   ORDER BY active_veto DESC, posterior_wr ASC, total_losses DESC
                   LIMIT 5"""
            ).fetchall():
                top_pats.append(
                    {
                        "pattern_key": str(r[0]),
                        "posterior_wr": round(float(r[1]), 4),
                        "n_eff": round(float(r[2]), 2),
                        "total_losses": int(r[3]),
                        "total_wins": int(r[4]),
                        "active_veto": bool(int(r[5])),
                    }
                )
        return {
            "enabled": True,
            "losses_analyzed_total": total,
            "losses_analyzed_epoch": ep,
            "total_closed_learned": learned,
            "vetoes_triggered": vetoes,
            "active_veto_patterns_count": active_vetos,
            "top_active_avoidance_patterns": top_pats,
        }
    except sqlite3.Error:
        return {
            "enabled": True,
            "losses_analyzed_total": 0,
            "losses_analyzed_epoch": 0,
            "total_closed_learned": 0,
            "vetoes_triggered": 0,
            "active_veto_patterns_count": 0,
            "top_active_avoidance_patterns": [],
        }
    finally:
        conn.close()


def build_shadow_modes_report(
    shadow_db_path: str | Path | None,
    *,
    payouts: dict[str, Any] | None = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    start_ms = daily_window_start_ms(now_ms)
    epoch_ms, epoch_version = get_shadow_scoreboard_epoch(shadow_db_path)
    effective_daily_start_ms = max(start_ms, epoch_ms) if epoch_ms is not None else start_ms
    pay = normalize_payouts(payouts)
    conn = _connect_ro(shadow_db_path)
    try:
        rows = _load_mode_rows(conn)
    finally:
        if conn is not None:
            conn.close()
    modes: dict[str, dict[str, Any]] = {}
    for m in SHADOW_MODES:
        all_rows = rows[m]
        epoch_rows = [it for it in all_rows if it[1] >= epoch_ms] if epoch_ms is not None else all_rows
        daily_rows = [it for it in all_rows if it[1] >= effective_daily_start_ms]
        daily_sum = summarize(daily_rows, pay)
        epoch_sum = summarize(epoch_rows, pay)
        all_sum = summarize(all_rows, pay)
        # When a fresh system epoch is active, evaluate discard state on the new cycle (not mixed with old version)
        eval_ref = epoch_sum if epoch_ms is not None else all_sum
        selectable, status, reason = mode_discard_state(daily_sum, eval_ref)
        # Histórico econômico negativo continua impedindo seleção, mesmo com epoch novo sem amostra.
        if int(all_sum.get("n") or 0) > 0 and float(all_sum.get("simulated_profit_usd_1x") or 0.0) < 0.0:
            selectable, status, reason = False, "DISCARDED_NEGATIVE_PROFIT", DISCARD_REASON_NEGATIVE
        modes[m] = {
            "mode": m,
            "label": MODE_LABELS[m],
            "daily": daily_sum,
            "since_epoch": epoch_sum,
            "all_time": all_sum,
            "selectable": selectable,
            "status": status,
            "discard_reason": reason,
        }
    selectable_modes = [m for m in SHADOW_MODES if modes[m]["selectable"]]
    discarded_modes = [m for m in SHADOW_MODES if not modes[m]["selectable"]]
    saved = get_selected_shadow_mode(shadow_db_path)
    effective = saved
    fallback = False
    if saved not in selectable_modes:
        fallback = True
        effective = None
        best_profit: float | None = None
        for m in selectable_modes:
            prof = float(modes[m]["all_time"].get("simulated_profit_usd_1x") or 0.0)
            if best_profit is None or prof > best_profit + 1e-12:
                effective, best_profit = m, prof
    daily_acc = _leader(modes, "daily", "hit_rate", require_non_negative_profit=True)
    daily_profit = _leader(modes, "daily", "simulated_profit_usd_1x", require_non_negative_profit=True)
    all_acc = _leader(modes, "all_time", "hit_rate", require_non_negative_profit=True)
    all_profit = _leader(modes, "all_time", "simulated_profit_usd_1x", require_non_negative_profit=True)
    return {
        "selectable_modes": selectable_modes,
        "discarded_modes": discarded_modes,
        "saved_selected_shadow_mode": saved,
        "selected_shadow_mode_fallback": fallback,
        "ok": True,
        "modes": modes,
        "modes_order": list(SHADOW_MODES),
        "selected_shadow_mode": effective,
        "default_shadow_mode": DEFAULT_SHADOW_MODE,
        "allowed_shadow_modes": list(SHADOW_MODES),
        "system_version": SHADOW_SYSTEM_VERSION,
        "scoreboard_epoch_active": epoch_ms is not None,
        "scoreboard_epoch_ms": epoch_ms,
        "scoreboard_epoch_version": epoch_version,
        "daily_reset_timezone": DAILY_RESET_TIMEZONE,
        "daily_window_start_ms": effective_daily_start_ms,
        "history_preserved": True,
        "online_loss_learner": _read_online_loss_learner_summary(shadow_db_path, epoch_ms=epoch_ms),
        "leaders": {
            "daily": {"highest_accuracy_mode": daily_acc, "highest_profit_mode": daily_profit},
            "all_time": {"highest_accuracy_mode": all_acc, "highest_profit_mode": all_profit},
        },
        "highest_accuracy_mode": daily_acc,
        "highest_profit_mode": daily_profit,
        "highest_accuracy_mode_all_time": all_acc,
        "highest_profit_mode_all_time": all_profit,
        "reference_payout_pct": REFERENCE_PAYOUT_PCT,
        **GUARDRAILS,
    }


# ---------------------------------------------------------------------------
# Lucro por ativo (scanner): diário + histórico, por intervalo 1m/5m/15m
# ---------------------------------------------------------------------------


def load_asset_outcome_rows(
    shadow_db_path: str | Path | None,
) -> dict[str, list[tuple[str, int, int]]]:
    """Por símbolo: lista (interval, ts_ms, hit) de shadow_predictions + chart_exhaustion liquidados."""
    out: dict[str, list[tuple[str, int, int]]] = {}
    conn = _connect_ro(shadow_db_path)
    if conn is None:
        return out
    try:
        if _table_exists(conn, "shadow_predictions"):
            for r in conn.execute(
                """SELECT symbol, interval, scored_at_ms, hit FROM shadow_predictions
                   WHERE scored_at_ms IS NOT NULL AND hit IS NOT NULL
                     AND prediction IN ('SHADOW_UP', 'SHADOW_DOWN')
                     AND interval IN ('1m', '5m', '15m')"""
            ).fetchall():
                out.setdefault(str(r["symbol"]).upper(), []).append(
                    (str(r["interval"]), int(r["scored_at_ms"]), 1 if int(r["hit"]) == 1 else 0)
                )
        if _table_exists(conn, "chart_exhaustion_shadow_signals"):
            for r in conn.execute(
                """SELECT symbol, interval, settled_at_ms, hit_close_to_close
                   FROM chart_exhaustion_shadow_signals
                   WHERE settled_at_ms IS NOT NULL AND hit_close_to_close IS NOT NULL
                     AND direction IN ('CALL', 'PUT')"""
            ).fetchall():
                out.setdefault(str(r["symbol"]).upper(), []).append(
                    (
                        str(r["interval"]),
                        int(r["settled_at_ms"]),
                        1 if int(r["hit_close_to_close"]) == 1 else 0,
                    )
                )
    except sqlite3.Error:
        return out
    finally:
        conn.close()
    return out


def _agg(items: list[tuple[str, int, int]], payout_pct: float) -> dict[str, Any]:
    n = len(items)
    wins = sum(1 for it in items if it[2] == 1)
    profit = wins * payout_pct / 100.0 - (n - wins) * STAKE_USD_1X
    return {
        "n": n,
        "wins": wins,
        "hit_rate": round(wins / n, 6) if n else None,
        "profit": round(profit, 6),
    }


def asset_profit_windows(
    rows: list[tuple[str, int, int]],
    payout_pct: float,
    start_ms: int,
    *,
    interval: str | None = None,
) -> dict[str, Any]:
    sel = [r for r in rows if interval is None or r[0] == interval]
    a = _agg(sel, payout_pct)
    d = _agg([r for r in sel if r[1] >= start_ms], payout_pct)
    res: dict[str, Any] = {
        "shadow_all_time_n": a["n"],
        "shadow_all_time_hit_rate": a["hit_rate"],
        "shadow_simulated_profit_usd_1x": a["profit"],
        "daily_n": d["n"],
        "daily_wins": d["wins"],
        "daily_losses": d["n"] - d["wins"],
        "daily_hit_rate": d["hit_rate"],
        "daily_simulated_profit_usd_1x": d["profit"],
    }
    if interval is None:
        by_iv: dict[str, Any] = {}
        for iv in ("1m", "5m", "15m"):
            sub = [r for r in sel if r[0] == iv]
            if not sub:
                continue
            ai = _agg(sub, payout_pct)
            di = _agg([r for r in sub if r[1] >= start_ms], payout_pct)
            by_iv[iv] = {
                "n": ai["n"],
                "hit_rate": ai["hit_rate"],
                "simulated_profit_usd_1x": ai["profit"],
                "daily_n": di["n"],
                "daily_hit_rate": di["hit_rate"],
                "daily_simulated_profit_usd_1x": di["profit"],
            }
        res["profit_by_interval"] = by_iv
    return res
