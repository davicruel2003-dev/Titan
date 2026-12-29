"""Avaliacao confirmatoria v2 com sincronizacao temporal. Nao altera o modelo congelado."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EVALUATION = "v2"
BOUNDARY_MS = 300_000
DELAY_MS = 15_000
RETRY_WINDOW_MS = 120_000
SAFETY_MARGIN_MS = 2_000
CLOCK_SOURCE = "relogio_do_sistema_utc"
CLOCK_UNCERTAINTY = "nao_medida_sem_fonte_ntp_externa"
# O candle de entrada so e armazenado depois de fechar. Aguarda dois ciclos e a janela de tentativas.
SETTLEMENT_GRACE_MS = 2 * BOUNDARY_MS + RETRY_WINDOW_MS
STEP_MS = {"5m": 300_000, "15m": 900_000, "30m": 1_800_000}

SCHEMA = """
CREATE TABLE IF NOT EXISTS combined_validation_v2_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS combined_validation_v2_boundaries (
    boundary_ms INTEGER PRIMARY KEY,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    first_attempt_ms INTEGER NOT NULL,
    closed_at_ms INTEGER,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS combined_validation_v2_records (
    record_id TEXT PRIMARY KEY,
    evaluation TEXT NOT NULL,
    model_version TEXT NOT NULL,
    model_hash TEXT NOT NULL,
    model_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    domain TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    boundary_ms INTEGER NOT NULL,
    candle_open_ts INTEGER NOT NULL,
    candle_close_ts INTEGER NOT NULL,
    calculation_started_at INTEGER NOT NULL,
    calculation_completed_at INTEGER NOT NULL,
    decision_confirmed_at INTEGER NOT NULL,
    persistence_started_at INTEGER NOT NULL,
    prediction_persisted_at INTEGER,
    prediction_available_at INTEGER,
    theoretical_entry_at INTEGER NOT NULL,
    actual_simulated_entry_at INTEGER,
    entry_price REAL,
    expiry_ts INTEGER,
    settlement_ts INTEGER,
    direction INTEGER NOT NULL,
    signal INTEGER NOT NULL,
    components TEXT NOT NULL,
    reason TEXT NOT NULL,
    clock_source TEXT NOT NULL,
    clock_uncertainty TEXT NOT NULL,
    state TEXT NOT NULL,
    outcome TEXT,
    executable_win INTEGER,
    tie INTEGER,
    valid INTEGER NOT NULL DEFAULT 0,
    UNIQUE (evaluation, asset, timeframe, candle_close_ts)
);
CREATE TABLE IF NOT EXISTS combined_validation_v2_violations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id TEXT,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL,
    at_ms INTEGER NOT NULL
);
CREATE TRIGGER IF NOT EXISTS combined_validation_v2_no_delete
BEFORE DELETE ON combined_validation_v2_records
BEGIN
    SELECT RAISE(ABORT, 'v2 records are immutable');
END;
CREATE TRIGGER IF NOT EXISTS combined_validation_v2_immutable
BEFORE UPDATE ON combined_validation_v2_records
BEGIN
    SELECT CASE WHEN
        NEW.record_id != OLD.record_id OR
        NEW.evaluation != OLD.evaluation OR
        NEW.model_version != OLD.model_version OR
        NEW.model_hash != OLD.model_hash OR
        NEW.model_id != OLD.model_id OR
        NEW.asset != OLD.asset OR
        NEW.domain != OLD.domain OR
        NEW.timeframe != OLD.timeframe OR
        NEW.boundary_ms != OLD.boundary_ms OR
        NEW.candle_open_ts != OLD.candle_open_ts OR
        NEW.candle_close_ts != OLD.candle_close_ts OR
        NEW.calculation_started_at != OLD.calculation_started_at OR
        NEW.calculation_completed_at != OLD.calculation_completed_at OR
        NEW.decision_confirmed_at != OLD.decision_confirmed_at OR
        NEW.persistence_started_at != OLD.persistence_started_at OR
        NEW.theoretical_entry_at != OLD.theoretical_entry_at OR
        NEW.direction != OLD.direction OR
        NEW.signal != OLD.signal OR
        NEW.components != OLD.components OR
        NEW.reason != OLD.reason OR
        NEW.clock_source != OLD.clock_source OR
        NEW.clock_uncertainty != OLD.clock_uncertainty OR
        (OLD.prediction_persisted_at IS NOT NULL AND NEW.prediction_persisted_at IS NOT OLD.prediction_persisted_at) OR
        (OLD.prediction_available_at IS NOT NULL AND NEW.prediction_available_at IS NOT OLD.prediction_available_at) OR
        (OLD.actual_simulated_entry_at IS NOT NULL AND NEW.actual_simulated_entry_at IS NOT OLD.actual_simulated_entry_at) OR
        (OLD.expiry_ts IS NOT NULL AND NEW.expiry_ts IS NOT OLD.expiry_ts) OR
        (OLD.settlement_ts IS NOT NULL AND NEW.settlement_ts IS NOT OLD.settlement_ts) OR
        (OLD.state IN ('SETTLED','NON_EXECUTABLE','INVALID') AND NEW.state != OLD.state)
    THEN RAISE(ABORT, 'v2 prediction fields are immutable') END;
END;
"""


def utc_iso(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat().replace("+00:00", "Z")


def now_ms() -> int:
    return int(time.time() * 1000)


def ensure_schema(engine: Any) -> None:
    engine._conn.executescript(SCHEMA)


def _meta(engine: Any, key: str) -> str | None:
    row = engine._conn.execute(
        "SELECT value FROM combined_validation_v2_meta WHERE key=?", (key,)
    ).fetchone()
    return None if row is None else str(row["value"])


def _set_meta(engine: Any, key: str, value: str) -> None:
    engine._conn.execute(
        "INSERT OR IGNORE INTO combined_validation_v2_meta(key, value) VALUES (?,?)",
        (key, value),
    )


def start_evaluation(engine: Any, at_ms: int) -> int:
    ensure_schema(engine)
    existing = _meta(engine, "v2_start_ms")
    if existing is not None:
        return int(existing)
    _set_meta(engine, "v2_start_ms", str(int(at_ms)))
    engine._conn.commit()
    return int(at_ms)


def settlement_fix_start(engine: Any) -> int:
    # Marca persistente da correcao; registros anteriores ficam fora da amostra.
    existing = _meta(engine, "settlement_fix_start_ms")
    if existing is not None:
        return int(existing)
    previous = engine._conn.execute(
        "SELECT COUNT(*) AS n FROM combined_validation_v2_records"
    ).fetchone()["n"]
    at = now_ms() if int(previous) else int(_meta(engine, "v2_start_ms") or now_ms())
    _set_meta(engine, "settlement_fix_start_ms", str(at))
    engine._conn.commit()
    return at


def boundary_at(at_ms: int) -> int:
    return (int(at_ms) // BOUNDARY_MS) * BOUNDARY_MS


def schedule(engine: Any, at_ms: int) -> dict[str, Any]:
    """Decide se o ciclo alinhado deve rodar. Nao preenche fronteiras perdidas."""
    ensure_schema(engine)
    start_evaluation(engine, at_ms)
    settlement_fix_start(engine)
    boundary = boundary_at(at_ms)
    record_missed_boundaries(engine, boundary, at_ms)
    if at_ms < boundary + DELAY_MS:
        return {"action": "wait", "boundary_ms": boundary}
    row = engine._conn.execute(
        "SELECT status, attempts FROM combined_validation_v2_boundaries WHERE boundary_ms=?",
        (boundary,),
    ).fetchone()
    if row is not None and row["status"] in ("done", "gap"):
        return {"action": "skip", "boundary_ms": boundary, "status": row["status"]}
    if at_ms > boundary + RETRY_WINDOW_MS:
        engine._conn.execute(
            """INSERT INTO combined_validation_v2_boundaries
               (boundary_ms, status, attempts, first_attempt_ms, closed_at_ms, reason)
               VALUES (?, 'gap', ?, ?, ?, 'janela_de_tentativas_esgotada')
               ON CONFLICT(boundary_ms) DO UPDATE SET
                 status='gap', closed_at_ms=excluded.closed_at_ms, reason=excluded.reason""",
            (boundary, 0 if row is None else int(row["attempts"]), at_ms, at_ms),
        )
        engine._conn.commit()
        return {"action": "gap", "boundary_ms": boundary}
    if row is None:
        engine._conn.execute(
            """INSERT INTO combined_validation_v2_boundaries
               (boundary_ms, status, attempts, first_attempt_ms) VALUES (?, 'pending', 1, ?)""",
            (boundary, at_ms),
        )
    else:
        engine._conn.execute(
            "UPDATE combined_validation_v2_boundaries SET attempts=attempts+1 WHERE boundary_ms=?",
            (boundary,),
        )
    engine._conn.commit()
    return {"action": "run", "boundary_ms": boundary}


def record_missed_boundaries(engine: Any, current_boundary: int, at_ms: int) -> int:
    """Registra somente lacunas entre o ultimo ciclo e o atual. Nao cria previsoes."""
    row = engine._conn.execute(
        """SELECT boundary_ms, status FROM combined_validation_v2_boundaries
           WHERE boundary_ms < ? ORDER BY boundary_ms DESC LIMIT 1""",
        (current_boundary,),
    ).fetchone()
    if row is None:
        return 0
    last = int(row["boundary_ms"])
    count = 0
    if row["status"] == "pending":
        engine._conn.execute(
            """UPDATE combined_validation_v2_boundaries
               SET status='gap', closed_at_ms=?, reason='coleta_interrompida_sem_reconstrucao'
               WHERE boundary_ms=? AND status='pending'""",
            (at_ms, last),
        )
        count += 1
    b = last + BOUNDARY_MS
    while b < current_boundary:
        engine._conn.execute(
            """INSERT OR IGNORE INTO combined_validation_v2_boundaries
               (boundary_ms, status, attempts, first_attempt_ms, closed_at_ms, reason)
               VALUES (?, 'gap', 0, ?, ?, 'coleta_interrompida_sem_reconstrucao')""",
            (b, at_ms, at_ms),
        )
        count += 1
        b += BOUNDARY_MS
    if count:
        engine._conn.commit()
    return count


def mark_boundary(engine: Any, boundary: int, status: str, at_ms: int, reason: str) -> None:
    engine._conn.execute(
        """UPDATE combined_validation_v2_boundaries
           SET status=?, closed_at_ms=?, reason=? WHERE boundary_ms=? AND status='pending'""",
        (status, at_ms, reason, boundary),
    )
    engine._conn.commit()


def _violation(engine: Any, record_id: str | None, kind: str, detail: str, at_ms: int) -> None:
    engine._conn.execute(
        "INSERT INTO combined_validation_v2_violations(record_id, kind, detail, at_ms) VALUES (?,?,?,?)",
        (record_id, kind, detail, at_ms),
    )


def _closed_bar(bars: list, close_ts: int, step: int) -> tuple[int, dict] | None:
    for i, bar in enumerate(bars):
        if int(bar["open_time_ms"]) + step == close_ts:
            return i, bar
    return None


def record_boundary(engine: Any, boundary: int, calc_started: int) -> dict[str, int]:
    from app import method_discovery as md
    from app.combined_validation import MODEL_VERSION, _components, _slots, model_hash

    ensure_schema(engine)
    start = int(_meta(engine, "v2_start_ms") or calc_started)
    settlement_fix_start(engine)
    digest = model_hash(md)
    breadth = engine._breadth_maps()
    pending = []
    missing = 0
    confirmed = 0
    for cand in _slots(engine):
        interval = cand["interval"]
        step = STEP_MS[interval]
        if boundary % step != 0:
            continue
        if boundary <= start:
            continue
        symbols = md.OTC_ASSETS if cand["domain"] == "XGLOBAL_OTC" else md.REAL_ASSETS
        for symbol in symbols:
            bars = engine._bars(symbol, interval)
            found = _closed_bar(bars, boundary, step)
            if found is None or len(bars) < 31:
                missing += 1
                continue
            i, bar = found
            if i < 30:
                missing += 1
                continue
            last = engine._conn.execute(
                """SELECT MAX(candle_close_ts) AS last FROM combined_validation_v2_records
                   WHERE asset=? AND timeframe=?""",
                (symbol, interval),
            ).fetchone()["last"]
            if last is not None and boundary < int(last):
                _violation(engine, None, "out_of_order", f"{symbol}:{interval}:{boundary}", calc_started)
                continue
            if last is not None and boundary == int(last):
                continue
            calc_done_start = now_ms()
            comps = _components(engine, cand, bars, i, symbol, breadth)
            if md._flat(bar):
                direction = 0
                reason = "decision_flat"
            else:
                direction = int(engine._signal(cand, bars, i, symbol, breadth))
                reason = "selecionado" if direction else "abaixo_do_limiar"
            calc_done = now_ms()
            confirmed_at = now_ms()
            pending.append({
                "record_id": f"v2:{MODEL_VERSION}:{symbol}:{interval}:{boundary}",
                "model_id": cand["id"],
                "asset": symbol,
                "domain": cand["domain"],
                "timeframe": interval,
                "candle_open_ts": int(bar["open_time_ms"]),
                "direction": direction,
                "components": ",".join(str(x) for x in comps),
                "reason": reason,
                "calculation_started_at": calc_started,
                "calculation_completed_at": calc_done,
                "decision_confirmed_at": confirmed_at,
                "calc_probe": calc_done_start,
            })
            confirmed += 1
    persistence_started = now_ms()
    added = 0
    for item in pending:
        try:
            engine._conn.execute(
                """INSERT INTO combined_validation_v2_records (
                    record_id, evaluation, model_version, model_hash, model_id, asset, domain, timeframe,
                    boundary_ms, candle_open_ts, candle_close_ts,
                    calculation_started_at, calculation_completed_at, decision_confirmed_at,
                    persistence_started_at, theoretical_entry_at, direction, signal, components, reason,
                    clock_source, clock_uncertainty, state
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    item["record_id"], EVALUATION, MODEL_VERSION, digest, item["model_id"],
                    item["asset"], item["domain"], item["timeframe"], boundary,
                    item["candle_open_ts"], boundary,
                    item["calculation_started_at"], item["calculation_completed_at"], item["decision_confirmed_at"],
                    persistence_started, boundary, item["direction"], int(item["direction"] != 0),
                    item["components"], item["reason"], CLOCK_SOURCE, CLOCK_UNCERTAINTY,
                    "PENDING" if item["direction"] else "ABSTAIN",
                ),
            )
            added += 1
        except Exception as exc:
            if "UNIQUE" not in str(exc):
                raise
    engine._conn.commit()
    persisted = now_ms()
    engine._conn.execute(
        """UPDATE combined_validation_v2_records
           SET prediction_persisted_at=?
           WHERE boundary_ms=? AND prediction_persisted_at IS NULL""",
        (persisted, boundary),
    )
    engine._conn.commit()
    available = now_ms()
    engine._conn.execute(
        """UPDATE combined_validation_v2_records
           SET prediction_available_at=?
           WHERE boundary_ms=? AND prediction_available_at IS NULL""",
        (available, boundary),
    )
    engine._conn.commit()
    return {"added": added, "missing": missing, "confirmed": confirmed}


def _next_open(engine: Any, asset: str, interval: str, after_ms: int):
    return engine._conn.execute(
        """SELECT open_time_ms, open, close FROM discovery_candles
           WHERE symbol=? AND interval=? AND open_time_ms > ?
           ORDER BY open_time_ms LIMIT 1""",
        (asset, interval, after_ms),
    ).fetchone()


def settle_v2(engine: Any, at_ms: int) -> int:
    ensure_schema(engine)
    fix_start = settlement_fix_start(engine)
    settled = 0
    rows = engine._conn.execute(
        """SELECT * FROM combined_validation_v2_records
           WHERE state IN ('PENDING','ABSTAIN','ENTERED','ABSTAIN_ENTERED')"""
    ).fetchall()
    for row in rows:
        step = STEP_MS[row["timeframe"]]
        # Preserva sem alteracao os registros anteriores a correcao, excluidos da amostra confirmatoria.
        if int(row["persistence_started_at"]) <= fix_start:
            continue
        if row["prediction_available_at"] is None:
            continue
        if row["actual_simulated_entry_at"] is None and row["state"] != "NON_EXECUTABLE":
            threshold = int(row["prediction_available_at"]) + SAFETY_MARGIN_MS
            nxt = _next_open(engine, row["asset"], row["timeframe"], threshold)
            limit = int(row["theoretical_entry_at"]) + step
            collection_deadline = limit + step + SETTLEMENT_GRACE_MS
            # Depois do prazo ja existente, nao atribui entrada retroativa a uma previsao
            # que ainda nao tinha entrada. Preserva a linha e a marca como nao executavel.
            if at_ms > collection_deadline:
                engine._conn.execute(
                    "UPDATE combined_validation_v2_records SET state='NON_EXECUTABLE' WHERE record_id=? AND actual_simulated_entry_at IS NULL",
                    (row["record_id"],),
                )
                _violation(
                    engine, row["record_id"], "entry_collection_deadline_expired",
                    "sem entrada retroativa; prazo de coleta esgotado", at_ms,
                )
                continue
            if nxt is None:
                if at_ms > collection_deadline:
                    engine._conn.execute(
                        "UPDATE combined_validation_v2_records SET state='NON_EXECUTABLE' WHERE record_id=? AND actual_simulated_entry_at IS NULL",
                        (row["record_id"],),
                    )
                continue
            entry_at = int(nxt["open_time_ms"])
            if entry_at <= int(row["prediction_available_at"]):
                _violation(engine, row["record_id"], "entry_before_availability", str(entry_at), at_ms)
                engine._conn.execute(
                    "UPDATE combined_validation_v2_records SET state='INVALID', valid=0 WHERE record_id=?",
                    (row["record_id"],),
                )
                continue
            if entry_at > limit:
                if at_ms > collection_deadline:
                    engine._conn.execute(
                        "UPDATE combined_validation_v2_records SET state='NON_EXECUTABLE' WHERE record_id=? AND actual_simulated_entry_at IS NULL",
                        (row["record_id"],),
                    )
                continue
            if row["prediction_persisted_at"] is not None and int(row["prediction_persisted_at"]) >= entry_at:
                _violation(engine, row["record_id"], "persisted_after_entry", str(entry_at), at_ms)
                engine._conn.execute(
                    "UPDATE combined_validation_v2_records SET state='INVALID', valid=0 WHERE record_id=?",
                    (row["record_id"],),
                )
                continue
            engine._conn.execute(
                """UPDATE combined_validation_v2_records
                   SET actual_simulated_entry_at=?, entry_price=?, expiry_ts=?, state=?
                   WHERE record_id=? AND actual_simulated_entry_at IS NULL""",
                (
                    entry_at, float(nxt["open"]), entry_at + step,
                    "ENTERED" if int(row["signal"]) else "ABSTAIN_ENTERED",
                    row["record_id"],
                ),
            )
        current = engine._conn.execute(
            "SELECT * FROM combined_validation_v2_records WHERE record_id=?", (row["record_id"],)
        ).fetchone()
        if current["actual_simulated_entry_at"] is None or current["state"] in ("SETTLED", "NON_EXECUTABLE", "INVALID"):
            continue
        expiry = int(current["expiry_ts"])
        if at_ms < expiry:
            continue
        candle = engine._conn.execute(
            """SELECT open, close, open_time_ms FROM discovery_candles
               WHERE symbol=? AND interval=? AND open_time_ms=?""",
            (current["asset"], current["timeframe"], int(current["actual_simulated_entry_at"])),
        ).fetchone()
        if candle is None:
            continue
        if int(candle["open_time_ms"]) != int(current["actual_simulated_entry_at"]):
            _violation(engine, current["record_id"], "settlement_link", "candle diferente da entrada", at_ms)
            continue
        move = float(candle["close"]) - float(candle["open"])
        direction = int(current["direction"])
        tie = 1 if move == 0 else 0
        if int(current["signal"]) == 0:
            outcome = "TIE" if tie else ("UP" if move > 0 else "DOWN")
            win = None
        else:
            win = 0 if tie else int((direction > 0 and move > 0) or (direction < 0 and move < 0))
            outcome = "TIE" if tie else ("WIN" if win else "LOSS")
        settled_at = now_ms()
        if settled_at < expiry:
            _violation(engine, current["record_id"], "settled_before_expiry", str(settled_at), at_ms)
            continue
        engine._conn.execute(
            """UPDATE combined_validation_v2_records
               SET state='SETTLED', outcome=?, executable_win=?, tie=?, settlement_ts=?, valid=?
               WHERE record_id=? AND settlement_ts IS NULL""",
            (outcome, win, tie, settled_at, 1 if int(current["signal"]) else 0, current["record_id"]),
        )
        settled += 1
    engine._conn.commit()
    return settled


def after_poll(engine: Any, boundary: int, calc_started: int) -> dict[str, int]:
    result = record_boundary(engine, boundary, calc_started)
    settle_v2(engine, now_ms())
    if result["missing"]:
        return result
    mark_boundary(engine, boundary, "done", now_ms(), "fechamento_confirmado")
    return result


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    xs = sorted(values)
    k = (len(xs) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 3)


def _majority() -> dict:
    path = Path(__file__).with_name("combined_validation_v2_preregistration.json")
    return json.loads(path.read_text())


def _cells(rows: list, prereg: dict) -> list:
    from app import combined_validation as cv

    out = []
    history = prereg["historical_majority"]
    for domain, interval in cv.CELLS:
        cell = [r for r in rows if r["domain"] == domain and r["timeframe"] == interval]
        signals = [r for r in cell if int(r["signal"]) == 1]
        resolved = [r for r in signals if r["state"] == "SETTLED" and int(r["valid"]) == 1]
        n = len(resolved)
        wins = sum(int(r["executable_win"] or 0) for r in resolved)
        up = down = ties = hist = hist_n = 0
        assets = history.get(f"{domain}:{interval}", {})
        for r in resolved:
            outcome = r["outcome"]
            direction = int(r["direction"])
            move = 0 if outcome == "TIE" or int(r["tie"] or 0) else direction if outcome == "WIN" else -direction
            if move > 0:
                up += 1
            elif move < 0:
                down += 1
            else:
                ties += 1
            h = assets.get(r["asset"], {}).get("direction")
            hd = 1 if h == "CALL" else -1 if h == "PUT" else 0
            if hd:
                hist_n += 1
                hist += int(move == hd)
        def rate(x, total=n):
            return round(x / total, 4) if total else None
        clustered = [
            {"decision_ts": r["candle_close_ts"], "win": int(r["executable_win"] or 0)}
            for r in resolved
        ]
        _, lo, hi = cv._cluster_ci(clustered, lambda r: r["win"])
        required = cv.REQUIRED_SAMPLE[domain]
        out.append({
            "domain": domain,
            "timeframe": interval,
            "evaluated": len(cell),
            "signals": len(signals),
            "resolved": n,
            "wins": wins,
            "pending": sum(r["state"] in ("PENDING", "ENTERED") for r in signals),
            "non_executable": sum(r["state"] == "NON_EXECUTABLE" for r in signals),
            "accuracy": rate(wins),
            "ci95": None if lo is None else [round(lo, 4), round(hi, 4)],
            "primary_reference": prereg["primary_reference"],
            "references": {
                "always_call": rate(up),
                "always_put": rate(down),
                "random_50_50": rate((up + down) / 2),
                "historical_majority": {
                    "n": hist_n,
                    "accuracy": rate(hist, hist_n),
                    "without_historical_majority": n - hist_n,
                },
                "ties": ties,
            },
            "required_sample": required,
            "sample_reached": n >= required,
            "edge_declared": False,
        })
    return out


def report_v2(engine: Any) -> dict[str, Any]:
    ensure_schema(engine)
    start = _meta(engine, "v2_start_ms")
    all_rows = engine._conn.execute("SELECT * FROM combined_validation_v2_records").fetchall()
    fix = _meta(engine, "settlement_fix_start_ms")
    fix_ms = None if fix is None else int(fix)
    rows = [r for r in all_rows if fix_ms is not None and int(r["persistence_started_at"]) > fix_ms]
    excluded = [r for r in all_rows if fix_ms is None or int(r["persistence_started_at"]) <= fix_ms]
    prereg_data = _majority()
    lags = []
    for row in rows:
        if row["prediction_available_at"] is not None:
            lags.append((int(row["prediction_available_at"]) - int(row["candle_close_ts"])) / 1000)
    signals = [r for r in rows if int(r["signal"]) == 1]
    valid = [r for r in signals if int(r["valid"]) == 1 and r["state"] == "SETTLED"]
    non_exec = [r for r in signals if r["state"] == "NON_EXECUTABLE"]
    invalid = [r for r in rows if r["state"] == "INVALID"]
    before = [
        r for r in rows
        if r["actual_simulated_entry_at"] is not None
        and r["prediction_available_at"] is not None
        and int(r["actual_simulated_entry_at"]) <= int(r["prediction_available_at"])
    ]
    boundaries = [dict(r) for r in engine._conn.execute(
        "SELECT * FROM combined_validation_v2_boundaries ORDER BY boundary_ms"
    )]
    violations = [dict(r) for r in engine._conn.execute(
        "SELECT record_id, kind, detail, at_ms FROM combined_validation_v2_violations ORDER BY id DESC LIMIT 20"
    )]
    prereg = prereg_data
    return {
        "evaluation": "v2",
        "label": "avaliacao_confirmatoria_separada",
        "v1_label": "nao_confirmatoria",
        "v2_start_ms": None if start is None else int(start),
        "v2_start_utc": utc_iso(None if start is None else int(start)),
        "confirmatory_start_ms": fix_ms,
        "confirmatory_start_utc": utc_iso(fix_ms),
        "excluded_before_settlement_fix": {
            "records": len(excluded),
            "signals": sum(int(r["signal"]) for r in excluded),
            "non_executable": sum(r["state"] == "NON_EXECUTABLE" for r in excluded),
            "reason": "excluidos_da_amostra_confirmatoria_por_erro_na_liquidacao_v2_anterior",
            "records_unchanged": True,
        },
        "settlement_grace_ms": SETTLEMENT_GRACE_MS,
        "cells": _cells(rows, prereg_data),
        "clock_source": CLOCK_SOURCE,
        "clock_uncertainty": CLOCK_UNCERTAINTY,
        "entry_rule": {
            "rule": "primeira abertura estritamente posterior a prediction_available_at + margem",
            "safety_margin_ms": SAFETY_MARGIN_MS,
            "limit": "abertura elegivel ate theoretical_entry_at + um passo do timeframe; depois disso, nao executavel",
            "immutable": True,
        },
        "schedule": {
            "boundary_ms": BOUNDARY_MS,
            "delay_ms": DELAY_MS,
            "retry_window_ms": RETRY_WINDOW_MS,
        },
        "records": len(rows),
        "signals": len(signals),
        "valid_settled_signals": len(valid),
        "non_executable_signals": len(non_exec),
        "invalid": len(invalid),
        "entries_before_availability": len(before),
        "latency_available_minus_close_s": {
            "n": len(lags),
            "p50": _pct(lags, 0.50),
            "p90": _pct(lags, 0.90),
            "p95": _pct(lags, 0.95),
            "p99": _pct(lags, 0.99),
        },
        "boundaries": boundaries[-12:],
        "violations": violations,
        "preregistration": prereg,
        "base_rate_per_asset": "removida_da_v2",
    }


def export_records(engine: Any, evaluation: str, limit: int, offset: int) -> dict[str, Any]:
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))
    if evaluation == "v2":
        ensure_schema(engine)
        total = engine._conn.execute("SELECT COUNT(*) AS n FROM combined_validation_v2_records").fetchone()["n"]
        rows = engine._conn.execute(
            "SELECT * FROM combined_validation_v2_records ORDER BY candle_close_ts, asset, timeframe LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        items = []
        fix = _meta(engine, "settlement_fix_start_ms")
        for row in rows:
            item = dict(row)
            included = fix is not None and int(row["persistence_started_at"]) > int(fix)
            item["confirmatory_sample"] = included
            item["exclusion_reason"] = None if included else "excluidos_da_amostra_confirmatoria_por_erro_na_liquidacao_v2_anterior"
            for key, value in list(item.items()):
                if key.endswith("_at") or key.endswith("_ts") or key in ("boundary_ms",):
                    item[key + "_utc"] = utc_iso(value if isinstance(value, int) else None)
            items.append(item)
    else:
        total = engine._conn.execute("SELECT COUNT(*) AS n FROM combined_validation_records").fetchone()["n"]
        rows = engine._conn.execute(
            "SELECT * FROM combined_validation_records ORDER BY decision_ts, asset, timeframe LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        items = [dict(row) for row in rows]
        evaluation = "v1"
    return {
        "evaluation": evaluation,
        "label": "nao_confirmatoria" if evaluation == "v1" else "confirmatoria_v2",
        "total": int(total),
        "limit": limit,
        "offset": offset,
        "next_offset": offset + limit if offset + limit < int(total) else None,
        "records": items,
    }
