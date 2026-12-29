"""Validação prospectiva do modelo combinado congelado. Não altera pesos nem lógica."""
from __future__ import annotations

import hashlib
import inspect
import json
import math
import time
from typing import Any

MODEL_VERSION = "combined-24-pr144"
COHORT = "frozen_combined"
ALPHA = 0.05
CELLS = (
    ("XGLOBAL_OTC", "5m"),
    ("XGLOBAL_OTC", "15m"),
    ("XGLOBAL_OTC", "30m"),
    ("XGLOBAL_REAL", "5m"),
    ("XGLOBAL_REAL", "15m"),
    ("XGLOBAL_REAL", "30m"),
)
REQUIRED_SAMPLE = {"XGLOBAL_OTC": 296, "XGLOBAL_REAL": 3171}
NEW_TOOLS = (
    "pullback", "sr_breakout", "sr_bounce", "engulfing", "rsi",
    "ma_cross", "bollinger", "htf_confirm", "frozen_logit", "combined_tools",
    "swing_structure", "double_reversal",
)
OVERLAP_GROUPS = {
    "niveis_htf_pullback_fechamento": ("round_number", "htf_confirm", "pullback", "candle_flow"),
    "rompimento_bollinger": ("sr_breakout", "bollinger"),
    "amplitude_antecipacao": ("market_breadth", "cross_asset_lead"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS combined_validation_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS combined_validation_records (
    record_id TEXT PRIMARY KEY,
    model_version TEXT NOT NULL,
    model_hash TEXT NOT NULL,
    model_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    domain TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    decision_ts INTEGER NOT NULL,
    written_at_ms INTEGER NOT NULL,
    direction INTEGER NOT NULL,
    reference_price REAL NOT NULL,
    entry_ts INTEGER NOT NULL,
    expiry_ts INTEGER NOT NULL,
    components TEXT NOT NULL,
    reason TEXT NOT NULL,
    evaluated INTEGER NOT NULL DEFAULT 1,
    signal INTEGER NOT NULL,
    state TEXT NOT NULL,
    outcome TEXT,
    executable_win INTEGER,
    tie INTEGER,
    entry_price REAL,
    entry_open_ts INTEGER,
    settled_at_ms INTEGER,
    payout_contemporaneous REAL,
    UNIQUE (model_version, asset, timeframe, decision_ts)
);
CREATE TRIGGER IF NOT EXISTS combined_validation_no_delete
BEFORE DELETE ON combined_validation_records
BEGIN
    SELECT RAISE(ABORT, 'validation records are immutable');
END;
CREATE TRIGGER IF NOT EXISTS combined_validation_immutable
BEFORE UPDATE ON combined_validation_records
BEGIN
    SELECT CASE WHEN
        NEW.record_id != OLD.record_id OR
        NEW.model_version != OLD.model_version OR
        NEW.model_hash != OLD.model_hash OR
        NEW.model_id != OLD.model_id OR
        NEW.asset != OLD.asset OR
        NEW.domain != OLD.domain OR
        NEW.timeframe != OLD.timeframe OR
        NEW.decision_ts != OLD.decision_ts OR
        NEW.written_at_ms != OLD.written_at_ms OR
        NEW.direction != OLD.direction OR
        NEW.reference_price != OLD.reference_price OR
        NEW.entry_ts != OLD.entry_ts OR
        NEW.expiry_ts != OLD.expiry_ts OR
        NEW.components != OLD.components OR
        NEW.reason != OLD.reason OR
        NEW.evaluated != OLD.evaluated OR
        NEW.signal != OLD.signal
    THEN RAISE(ABORT, 'prediction fields are immutable') END;
    SELECT CASE WHEN OLD.state = 'SETTLED' THEN RAISE(ABORT, 'settlement already recorded') END;
END;
"""


def model_hash(discovery_module: Any) -> str:
    payload = {
        "version": MODEL_VERSION,
        "features": list(discovery_module.COMBINED_FEATURES),
        "params": discovery_module.COMBINED_PARAM,
        "model": discovery_module.COMBINED_MODEL,
        "frozen_logit": discovery_module.FROZEN_LOGIT,
        "combined_direction": inspect.getsource(discovery_module.MethodDiscovery._combined_direction),
        "tool_signal": inspect.getsource(discovery_module.MethodDiscovery._tool_signal),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _components(engine: Any, cand: Any, bars: list, i: int, symbol: str, breadth: dict) -> list[int]:
    spec = engine_spec(engine, cand["domain"])
    xs = []
    for family in spec["features"]:
        if family == "market_breadth":
            xs.append(int(engine._tool_signal("market_breadth", 70, cand, bars, i, symbol, breadth)))
        elif family == "online_logit":
            xs.append(int(engine._causal_online_logit(symbol, cand["interval"], bars, i)))
        elif family == "cross_asset_lead":
            xs.append(int(engine._tool_signal("cross_asset_lead", 1, cand, bars, i, symbol, breadth)))
        elif family == "frozen_logit":
            if i < 20 or bars[i]["close"] == 0:
                xs.append(0)
            else:
                p_frozen = engine._frozen_logit_prob(cand["domain"], bars, i)
                xs.append(1 if p_frozen >= 0.52 else -1 if p_frozen <= 0.48 else 0)
        else:
            xs.append(int(engine._tool_signal(family, engine_param(engine, family), cand, bars, i, symbol, breadth)))
    return xs


def engine_spec(engine: Any, domain: str) -> dict:
    from app import method_discovery as md
    return md.COMBINED_MODEL.get(domain) or md.COMBINED_MODEL["XGLOBAL_OTC"]


def engine_param(engine: Any, family: str) -> int:
    from app import method_discovery as md
    return int(md.COMBINED_PARAM.get(family, 1))


def ensure_schema(engine: Any) -> None:
    engine._conn.executescript(SCHEMA)


def freeze_timestamp(engine: Any, now_ms: int) -> int:
    row = engine._conn.execute(
        "SELECT value FROM combined_validation_meta WHERE key='freeze_ms'"
    ).fetchone()
    if row:
        return int(row["value"])
    engine._conn.execute(
        "INSERT INTO combined_validation_meta(key, value) VALUES ('freeze_ms', ?)",
        (str(int(now_ms)),),
    )
    engine._conn.commit()
    return int(now_ms)


def ensure_slots(engine: Any, now_ms: int) -> int:
    cols = {r[1] for r in engine._conn.execute("PRAGMA table_info(discovery_variants)")}
    if "cohort" not in cols:
        engine._conn.execute("ALTER TABLE discovery_variants ADD COLUMN cohort TEXT NOT NULL DEFAULT 'core'")
    added = 0
    present = {
        (r["domain"], r["interval"])
        for r in engine._conn.execute(
            "SELECT domain, interval FROM discovery_variants WHERE family='combined_tools'"
        )
    }
    for domain, interval in CELLS:
        if (domain, interval) in present:
            if interval == "15m":
                engine._conn.execute(
                    """UPDATE discovery_variants SET cohort='frozen_combined'
                       WHERE family='combined_tools' AND domain=? AND interval='15m' AND active=1""",
                    (domain,),
                )
            continue
        genome = {
            "tools": [{"family": "combined_tools", "param": 1}],
            "vote": "all",
            "invert": 0,
            "domain": domain,
            "interval": interval,
            "vol_filter": "any",
            "session": "any",
            "assets": "all",
        }
        vid = engine._insert_variant(genome, now_ms, None)
        engine._conn.execute(
            "UPDATE discovery_variants SET cohort='frozen_combined' WHERE id=?",
            (vid,),
        )
        added += 1
    engine._conn.commit()
    return added


def deactivate_duplicate_slots(engine: Any, now_ms: int) -> int:
    """Mantém a primeira vaga de cada célula. Desativa cópias sem apagar histórico."""
    retired = 0
    for domain, interval in CELLS:
        rows = engine._conn.execute(
            """SELECT id, active, retire_reason FROM discovery_variants
               WHERE family='combined_tools' AND domain=? AND interval=?
                 AND cohort IN ('classic_tools', 'frozen_combined', 'frozen_combined_duplicate')
               ORDER BY created_at_ms, rowid""",
            (domain, interval),
        ).fetchall()
        for row in rows[1:]:
            if int(row["active"]) == 1:
                engine._conn.execute(
                    """UPDATE discovery_variants
                       SET active=0, cohort='frozen_combined_duplicate',
                           retired_at_ms=?, retire_reason='duplicado_modelo_congelado'
                       WHERE id=?""",
                    (int(now_ms), row["id"]),
                )
                engine._conn.execute(
                    "UPDATE variant_registry SET retired=1 WHERE model_id=?", (row["id"],)
                )
                retired += 1
    if retired:
        engine._conn.commit()
    return retired


def _slots(engine: Any) -> list:
    return engine._conn.execute(
        """SELECT * FROM discovery_variants
           WHERE family='combined_tools' AND active=1
             AND interval IN ('5m','15m','30m')"""
    ).fetchall()


def record(engine: Any, now_ms: int) -> int:
    from app.method_discovery import OTC_ASSETS, REAL_ASSETS, STEP_MS, _flat

    ensure_schema(engine)
    freeze = freeze_timestamp(engine, now_ms)
    digest = model_hash(__import__("app.method_discovery", fromlist=["*"]))
    breadth = engine._breadth_maps()
    added = 0
    for cand in _slots(engine):
        interval = cand["interval"]
        step = STEP_MS[interval]
        symbols = OTC_ASSETS if cand["domain"] == "XGLOBAL_OTC" else REAL_ASSETS
        for symbol in symbols:
            bars = engine._bars(symbol, interval)
            if len(bars) < 31:
                continue
            for i in range(30, len(bars)):
                a = bars[i]
                decision_ts = int(a["open_time_ms"]) + step
                if decision_ts <= freeze or decision_ts > now_ms:
                    continue
                if now_ms >= decision_ts + step:
                    continue
                if decision_ts <= int(cand["created_at_ms"]):
                    continue
                comps = _components(engine, cand, bars, i, symbol, breadth)
                if _flat(a):
                    direction = 0
                    reason = "decision_flat"
                else:
                    direction = int(engine._signal(cand, bars, i, symbol, breadth))
                    reason = "selecionado" if direction else "abaixo_do_limiar"
                record_id = f"{MODEL_VERSION}:{symbol}:{interval}:{decision_ts}"
                try:
                    engine._conn.execute(
                        """INSERT INTO combined_validation_records (
                            record_id, model_version, model_hash, model_id, asset, domain, timeframe,
                            decision_ts, written_at_ms, direction, reference_price, entry_ts, expiry_ts,
                            components, reason, evaluated, signal, state
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            record_id, MODEL_VERSION, digest, cand["id"], symbol, cand["domain"], interval,
                            decision_ts, now_ms, direction, float(a["close"]), decision_ts, decision_ts + step,
                            ",".join(str(x) for x in comps), reason, 1, int(direction != 0),
                            "PENDING" if direction else "ABSTAIN",
                        ),
                    )
                    added += 1
                except Exception as exc:
                    if "UNIQUE" not in str(exc) and "immutable" not in str(exc):
                        raise
    engine._conn.commit()
    return added


def settle(engine: Any, now_ms: int) -> int:
    from app.method_discovery import STEP_MS

    ensure_schema(engine)
    settled = 0
    rows = engine._conn.execute(
        "SELECT * FROM combined_validation_records WHERE state='PENDING'"
    ).fetchall()
    for row in rows:
        step = STEP_MS[row["timeframe"]]
        nxt = engine._conn.execute(
            """SELECT open_time_ms, open, close FROM discovery_candles
               WHERE symbol=? AND interval=? AND open_time_ms > ?
               ORDER BY open_time_ms LIMIT 1""",
            (row["asset"], row["timeframe"], int(row["written_at_ms"])),
        ).fetchone()
        if nxt is None:
            continue
        if row["entry_price"] is None:
            engine._conn.execute(
                """UPDATE combined_validation_records
                   SET entry_price=?, entry_open_ts=?
                   WHERE record_id=? AND entry_price IS NULL AND state='PENDING'""",
                (nxt["open"], nxt["open_time_ms"], row["record_id"]),
            )
        if now_ms < int(nxt["open_time_ms"]) + step:
            continue
        entry = nxt["open"] if row["entry_price"] is None else row["entry_price"]
        move = float(nxt["close"]) - float(entry)
        direction = int(row["direction"])
        tie = 1 if move == 0 else 0
        win = 0 if tie else int((direction > 0 and move > 0) or (direction < 0 and move < 0))
        outcome = "TIE" if tie else ("WIN" if win else "LOSS")
        engine._conn.execute(
            """UPDATE combined_validation_records
               SET state='SETTLED', outcome=?, executable_win=?, tie=?, settled_at_ms=?,
                   entry_price=COALESCE(entry_price, ?), entry_open_ts=COALESCE(entry_open_ts, ?)
               WHERE record_id=? AND state='PENDING'""",
            (outcome, win, tie, now_ms, nxt["open"], nxt["open_time_ms"], row["record_id"]),
        )
        settled += 1
    # Abstentions can be resolved for base-rate only, without becoming signals.
    abst = engine._conn.execute(
        "SELECT * FROM combined_validation_records WHERE state='ABSTAIN' AND outcome IS NULL"
    ).fetchall()
    for row in abst:
        step = STEP_MS[row["timeframe"]]
        nxt = engine._conn.execute(
            """SELECT open_time_ms, open, close FROM discovery_candles
               WHERE symbol=? AND interval=? AND open_time_ms > ?
               ORDER BY open_time_ms LIMIT 1""",
            (row["asset"], row["timeframe"], int(row["written_at_ms"])),
        ).fetchone()
        if nxt is None or now_ms < int(nxt["open_time_ms"]) + step:
            continue
        move = float(nxt["close"]) - float(nxt["open"])
        outcome = "TIE" if move == 0 else ("UP" if move > 0 else "DOWN")
        engine._conn.execute(
            """UPDATE combined_validation_records
               SET outcome=?, tie=?, settled_at_ms=?, entry_price=?, entry_open_ts=?
               WHERE record_id=? AND state='ABSTAIN' AND outcome IS NULL""",
            (outcome, int(move == 0), now_ms, nxt["open"], nxt["open_time_ms"], row["record_id"]),
        )
    engine._conn.commit()
    return settled


def run_cycle(engine: Any, now_ms: int) -> dict[str, int]:
    ensure_schema(engine)
    added_slots = ensure_slots(engine, now_ms)
    deactivate_duplicate_slots(engine, now_ms)
    written = record(engine, now_ms)
    settled = settle(engine, now_ms)
    return {"slots_added": added_slots, "written": written, "settled": settled}


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _cluster_ci(rows: list, value_fn) -> tuple[float | None, float | None, float | None]:
    groups: dict[int, list[float]] = {}
    for row in rows:
        groups.setdefault(int(row["decision_ts"]), []).append(float(value_fn(row)))
    clusters = [sum(v) / len(v) for v in groups.values()]
    if not clusters:
        return None, None, None
    mu = sum(clusters) / len(clusters)
    if len(clusters) < 2:
        return mu, None, None
    var = sum((x - mu) ** 2 for x in clusters) / (len(clusters) - 1)
    se = math.sqrt(var / len(clusters))
    return mu, mu - 1.96 * se, mu + 1.96 * se


def report(engine: Any, now_ms: int | None = None) -> dict[str, Any]:
    from app import method_discovery as md

    ensure_schema(engine)
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    freeze_row = engine._conn.execute(
        "SELECT value FROM combined_validation_meta WHERE key='freeze_ms'"
    ).fetchone()
    freeze = int(freeze_row["value"]) if freeze_row else None
    digest = model_hash(md)
    stored_hash = engine._conn.execute(
        "SELECT model_hash, COUNT(*) AS n FROM combined_validation_records GROUP BY model_hash"
    ).fetchall()
    cells = []
    for domain, interval in CELLS:
        rows = engine._conn.execute(
            """SELECT * FROM combined_validation_records
               WHERE domain=? AND timeframe=? AND model_version=?
               ORDER BY decision_ts, asset""",
            (domain, interval, MODEL_VERSION),
        ).fetchall()
        evaluated = len(rows)
        signals = [r for r in rows if int(r["signal"]) == 1]
        resolved = [r for r in signals if r["state"] == "SETTLED"]
        wins = sum(int(r["executable_win"] or 0) for r in resolved)
        acc = wins / len(resolved) if resolved else None
        evaluated_resolved = [r for r in rows if r["outcome"] is not None]
        up = 0
        down = 0
        for r in evaluated_resolved:
            if r["outcome"] in ("UP", "WIN", "LOSS", "TIE"):
                # reconstruct direction of market from outcome only when stored as UP/DOWN
                pass
        # Base rate from evaluated candles with known market direction.
        market = []
        for r in evaluated_resolved:
            if r["outcome"] == "UP":
                market.append(1)
            elif r["outcome"] == "DOWN":
                market.append(-1)
            elif r["state"] == "SETTLED" and r["outcome"] == "TIE":
                market.append(0)
            elif r["state"] == "SETTLED":
                direction = int(r["direction"])
                win = int(r["executable_win"] or 0)
                if r["outcome"] == "TIE" or int(r["tie"] or 0) == 1:
                    market.append(0)
                elif win:
                    market.append(direction)
                else:
                    market.append(-direction)
        up_rate = (sum(1 for m in market if m > 0) / len(market)) if market else None
        base_vals = []
        if up_rate is not None:
            for r in resolved:
                base_vals.append(up_rate if int(r["direction"]) > 0 else 1 - up_rate)
        base = _mean(base_vals)
        diff = None if acc is None or base is None else acc - base
        mu, lo, hi = _cluster_ci(resolved, lambda r: int(r["executable_win"] or 0))
        required = REQUIRED_SAMPLE[domain]
        reached = len(resolved) >= required
        halves = None
        if len(resolved) >= 2:
            mid = len(resolved) // 2
            def half_acc(part):
                return None if not part else sum(int(x["executable_win"] or 0) for x in part) / len(part)
            halves = {"first": half_acc(resolved[:mid]), "second": half_acc(resolved[mid:])}
        by_asset = {}
        for r in resolved:
            item = by_asset.setdefault(r["asset"], {"resolved": 0, "wins": 0})
            item["resolved"] += 1
            item["wins"] += int(r["executable_win"] or 0)
        for item in by_asset.values():
            item["accuracy"] = item["wins"] / item["resolved"] if item["resolved"] else None
        by_dir = {"CALL": {"resolved": 0, "wins": 0}, "PUT": {"resolved": 0, "wins": 0}}
        for r in resolved:
            key = "CALL" if int(r["direction"]) > 0 else "PUT"
            by_dir[key]["resolved"] += 1
            by_dir[key]["wins"] += int(r["executable_win"] or 0)
        for item in by_dir.values():
            item["accuracy"] = item["wins"] / item["resolved"] if item["resolved"] else None
        pending = sum(1 for r in signals if r["state"] == "PENDING")
        overdue = sum(
            1 for r in signals
            if r["state"] == "PENDING" and now_ms > int(r["expiry_ts"]) + md.STEP_MS[interval]
        )
        comp_ok = sum(1 for r in rows if len(str(r["components"]).split(",")) == 24)
        dup = engine._conn.execute(
            """SELECT COUNT(*) AS n FROM (
                 SELECT asset, timeframe, decision_ts, COUNT(*) AS c
                 FROM combined_validation_records
                 WHERE domain=? AND timeframe=?
                 GROUP BY asset, timeframe, decision_ts HAVING c > 1
               )""",
            (domain, interval),
        ).fetchone()["n"]
        written_after = sum(1 for r in rows if int(r["written_at_ms"]) < int(r["expiry_ts"]))
        cells.append({
            "domain": domain,
            "timeframe": interval,
            "evaluated_candles": evaluated,
            "signals": len(signals),
            "resolved": len(resolved),
            "pending_signals": pending,
            "accuracy": None if acc is None else round(acc, 4),
            "base_rate": None if base is None else round(base, 4),
            "base_rate_method": "frequencia_de_alta_nos_candles_resolvidos_da_celula_ponderada_pelas_direcoes_dos_sinais",
            "difference": None if diff is None else round(diff, 4),
            "ci95": None if lo is None else [round(lo, 4), round(hi, 4)],
            "ci_method": "media_por_horario_de_decisao_agrupando_ativos",
            "expectancy": "unavailable",
            "expectancy_reason": "sem payout contemporaneo",
            "illustrative_expectancy": None,
            "by_asset": by_asset,
            "by_direction": by_dir,
            "temporal_stability": halves,
            "signal_frequency": None if not evaluated else round(len(signals) / evaluated, 4),
            "rejection_rate": None if not evaluated else round((evaluated - len(signals)) / evaluated, 4),
            "required_sample": required,
            "sample_reached": reached,
            "edge_declared": False,
            "decision": "AMOSTRA_INSUFICIENTE" if not reached else "AMOSTRA_ATINGIDA_SEM_DECLARAR_ATE_REGRA",
            "integrity": {
                "duplicates": int(dup),
                "orphan_outcomes": int(engine._conn.execute(
                    """SELECT COUNT(*) AS n FROM combined_validation_records r
                       WHERE r.domain=? AND r.timeframe=? AND r.model_version=?
                         AND (r.outcome IS NOT NULL OR r.state='SETTLED')
                         AND (
                           NOT EXISTS (SELECT 1 FROM discovery_variants v WHERE v.id=r.model_id)
                           OR r.record_id != (r.model_version || ':' || r.asset || ':' || r.timeframe || ':' || r.decision_ts)
                           OR r.outcome IS NULL OR r.settled_at_ms IS NULL
                           OR r.settled_at_ms < r.written_at_ms
                         )""",
                    (domain, interval, MODEL_VERSION),
                ).fetchone()["n"]),
                "overdue_unresolved": overdue,
                "components_complete": comp_ok,
                "records": evaluated,
                "written_before_expiry": written_after,
            },
        })
        if reached:
            cells[-1]["decision"] = "NAO_DECLARAR_VANTAGEM_AUTOMATICAMENTE"
    # overlap
    overlap = {}
    names = list(md.COMBINED_FEATURES)
    all_rows = engine._conn.execute(
        "SELECT components FROM combined_validation_records WHERE model_version=?",
        (MODEL_VERSION,),
    ).fetchall()
    parsed = []
    for r in all_rows:
        parts = str(r["components"]).split(",")
        if len(parts) == len(names):
            parsed.append([int(x) for x in parts])
    for group, members in OVERLAP_GROUPS.items():
        idx = [names.index(m) for m in members]
        both = 0
        agree = 0
        for vec in parsed:
            vals = [vec[i] for i in idx]
            nz = [v for v in vals if v != 0]
            if len(nz) >= 2:
                both += 1
                if all(v == nz[0] for v in nz):
                    agree += 1
        overlap[group] = {
            "members": list(members),
            "rows_with_two_or_more_signals": both,
            "same_direction": agree,
            "agreement": None if both == 0 else round(agree / both, 4),
        }
    registered = []
    cols = {r[1] for r in engine._conn.execute("PRAGMA table_info(discovery_variants)")}
    if "cohort" in cols:
        for r in engine._conn.execute(
            "SELECT family, domain, interval, active, cohort FROM discovery_variants WHERE family IN (%s)"
            % ",".join("?" for _ in NEW_TOOLS),
            NEW_TOOLS,
        ):
            registered.append(dict(r))
    slots = [
        dict(r) for r in engine._conn.execute(
            "SELECT id, domain, interval, active, cohort, created_at_ms FROM discovery_variants WHERE family='combined_tools'"
        )
    ]
    tool_counts = {}
    for tool in NEW_TOOLS:
        slots_tool = [r for r in registered if r["family"] == tool]
        ledger = engine._conn.execute(
            """SELECT COUNT(*) AS registered,
                      COALESCE(SUM(CASE WHEN p.state='SETTLED' THEN 1 ELSE 0 END), 0) AS settled,
                      COALESCE(SUM(CASE WHEN p.state='PENDING' THEN 1 ELSE 0 END), 0) AS pending
               FROM prediction_ledger p
               JOIN discovery_variants v ON v.id=p.model_id
               WHERE v.family=? AND p.legacy=0 AND (? IS NULL OR p.decision_ts > ?)""",
            (tool, freeze, freeze),
        ).fetchone()
        item = {
            "registered_slots": len(slots_tool),
            "active_slots": sum(1 for r in slots_tool if int(r["active"]) == 1),
            "ledger_predictions_after_freeze": int(ledger["registered"]),
            "ledger_settled": int(ledger["settled"]),
            "ledger_pending": int(ledger["pending"]),
        }
        if tool in names:
            j = names.index(tool)
            nonzero = sum(1 for vec in parsed if vec[j] != 0)
            item["combined_component_recorded"] = len(parsed)
            item["combined_component_signals"] = nonzero
            item["combined_component_zero"] = len(parsed) - nonzero
        else:
            totals = engine._conn.execute(
                """SELECT COUNT(*) AS evaluated, COALESCE(SUM(signal), 0) AS signals
                   FROM combined_validation_records WHERE model_version=?""",
                (MODEL_VERSION,),
            ).fetchone()
            item["combined_component_recorded"] = int(totals["evaluated"])
            item["combined_component_signals"] = int(totals["signals"])
            item["combined_component_zero"] = int(totals["evaluated"]) - int(totals["signals"])
        tool_counts[tool] = item

    orphan_ledger = engine._conn.execute(
        """SELECT COUNT(*) AS n FROM prediction_ledger p
           WHERE (p.outcome IS NOT NULL OR p.state='SETTLED')
             AND NOT EXISTS (SELECT 1 FROM discovery_variants v WHERE v.id=p.model_id)"""
    ).fetchone()["n"]
    orphan_trades = engine._conn.execute(
        """SELECT COUNT(*) AS n FROM discovery_trades t
           WHERE t.win IS NOT NULL
             AND NOT EXISTS (SELECT 1 FROM discovery_variants v WHERE v.id=t.candidate_id)"""
    ).fetchone()["n"]

    gaps = []
    for domain, interval in CELLS:
        step = md.STEP_MS[interval]
        for symbol_row in engine._conn.execute(
            """SELECT asset, MIN(decision_ts) AS a, MAX(decision_ts) AS b, COUNT(*) AS n
               FROM combined_validation_records WHERE domain=? AND timeframe=? GROUP BY asset""",
            (domain, interval),
        ):
            span = int((symbol_row["b"] - symbol_row["a"]) / step) + 1
            missing = max(0, span - int(symbol_row["n"]))
            if missing:
                gaps.append({
                    "domain": domain,
                    "timeframe": interval,
                    "asset": symbol_row["asset"],
                    "missing_decisions": missing,
                })
    return {
        "shadow_only": True,
        "DECISION": "AGUARDAR",
        "REAL_ORDERS": 0,
        "cost": "R$ 0",
        "model_version": MODEL_VERSION,
        "model_hash": digest,
        "stored_hashes": [dict(r) for r in stored_hash],
        "freeze_ms": freeze,
        "preregistration": {
            "cells": [f"{d}:{iv}" for d, iv in CELLS],
            "required_sample_resolved_signals": REQUIRED_SAMPLE,
            "multiple_testing": "bonferroni_6_celulas",
            "alpha": ALPHA,
            "alpha_adjusted": ALPHA / 6,
            "inference": "intervalo_por_agrupamento_de_horario_de_decisao",
            "rule": "Nao declarar vantagem antes da amostra pre-registrada da celula. Depois, exigir expectativa liquida positiva somente com payout contemporaneo, limite inferior acima do breakeven e estabilidade nas duas metades. Sem payout contemporaneo, expectativa fica indisponivel e lucro nao e declarado.",
            "only_after_freeze": True,
        },
        "cells": cells,
        "overlap": overlap,
        "new_tool_registration": registered,
        "new_tool_registration_counts": tool_counts,
        "integrity": {
            "orphan_outcomes": sum(c["integrity"]["orphan_outcomes"] for c in cells),
            "orphan_ledger_outcomes": int(orphan_ledger),
            "orphan_discovery_trades": int(orphan_trades),
            "active_combined_slots": sum(1 for s in slots if int(s["active"]) == 1),
            "deactivated_duplicate_slots": sum(1 for s in slots if s["cohort"] == "frozen_combined_duplicate"),
        },
        "combined_slots": slots,
        "collection_gaps": gaps,
        "edge_declared": False,
    }
